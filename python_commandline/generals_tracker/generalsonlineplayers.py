import json
import requests
import psycopg
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

# Configuration
PLAYERS_URL = "https://www.generals.online/online/players"
TIMEOUT = 10  # seconds
CONFIG_PATH = Path(__file__).with_name("generals_dev_spec.json")

def load_config():
    """Load application settings and accept either Players key casing."""
    with CONFIG_PATH.open(encoding="utf-8") as config_file:
        config = json.load(config_file)

    players_key = next(
        (key for key in config if key.casefold() == "players"), None
    )
    if players_key is None or not isinstance(config[players_key], dict):
        raise ValueError("Config must contain a Players object.")
    return config, config[players_key]

def configured_user_handles(configured_users):
    """Yield each nonempty configured (user name, handle) pair."""
    for user_name, handles in configured_users.items():
        if isinstance(handles, str):
            handles = [handles]
        if not isinstance(handles, list):
            raise ValueError(f"Handles for {user_name!r} must be a list.")

        for handle in handles:
            handle = str(handle).strip()
            if handle:
                yield str(user_name), handle

def fetch_and_parse_players(handles):
    """Search the public players list for each supplied handle."""
    players_by_name = {}

    for handle in handles:
        next_page_url = PLAYERS_URL
        params = {"q": handle}
        visited_urls = set()

        while next_page_url is not None:
            if next_page_url in visited_urls:
                raise ValueError("The players page returned a pagination loop.")
            visited_urls.add(next_page_url)

            response = requests.get(
                next_page_url, params=params, timeout=TIMEOUT
            )
            response.raise_for_status()
            params = None
            soup = BeautifulSoup(response.text, "html.parser")
            player_list = soup.select_one("ul.player-list")
            if player_list is None:
                if soup.select_one(".play-empty") is None:
                    raise ValueError(
                        "The players page did not contain the expected player list."
                    )
                rows = []
            else:
                rows = player_list.select("li.player-row")

            for row in rows:
                name_element = row.select_one("strong")
                status_element = row.select_one(".player-where")
                if not all((name_element, status_element)):
                    raise ValueError("A player row is missing its name or status.")

                discriminator = name_element.select_one("small")
                if discriminator is not None:
                    discriminator.decompose()
                name = name_element.get_text(" ", strip=True)
                raw_status = status_element.get_text(" ", strip=True)
                if not all((name, raw_status)):
                    raise ValueError("A player row contains an empty name or status.")

                normalized_status = raw_status.lower()
                if "game" in normalized_status or "playing" in normalized_status:
                    status = "game"
                elif any(
                    keyword in normalized_status
                    for keyword in ("lobby", "staging", "idle", "waiting")
                ):
                    status = "lobby"
                else:
                    status = raw_status

                players_by_name.setdefault(name.casefold(), {
                    "name": name,
                    "status": status,
                    "duration": 0.0,
                })

            next_page = soup.select_one(".list-pager a[rel='next']")
            next_page_url = (
                urljoin(response.url, next_page["href"])
                if next_page is not None
                else None
            )

    return list(players_by_name.values())

def get_postgres_connection(config):
    """Create a PostgreSQL connection from the JSON postgres settings."""
    postgres_config = config.get("postgres")
    if not isinstance(postgres_config, dict):
        raise ValueError("Config must contain a postgres object.")

    return psycopg.connect(
        host=postgres_config["host"],
        port=postgres_config.get("port", 5432),
        dbname=postgres_config["database"],
        user=postgres_config["username"],
        password=postgres_config["password"],
    )

def ensure_database_schema(cursor):
    """Create the users and sessions tables if they do not already exist."""
    schema_path = Path(__file__).with_name("generals_schema.sql")
    cursor.execute(schema_path.read_text(encoding="utf-8"), prepare=False)

def sync_users(cursor, configured_users):
    """Upsert every configured owner/handle pair into users."""
    for user_name, handle in configured_user_handles(configured_users):
        cursor.execute(
            """
            INSERT INTO tesla.users (user_name, handle)
            VALUES (%s, %s)
            ON CONFLICT (user_name, handle)
            DO NOTHING
            """,
            (user_name, handle),
        )

def get_tracked_handles(config, configured_users):
    """Return unique handles from the config and users table."""
    handles = {
        handle.casefold(): handle
        for _, handle in configured_user_handles(configured_users)
    }

    with get_postgres_connection(config) as connection:
        with connection.cursor() as cursor:
            ensure_database_schema(cursor)
            sync_users(cursor, configured_users)
            cursor.execute(
                """
                SELECT DISTINCT handle
                FROM tesla.users
                WHERE BTRIM(handle) <> ''
                """
            )
            for (handle,) in cursor.fetchall():
                handle = str(handle).strip()
                if handle:
                    handles.setdefault(handle.casefold(), handle)

    return list(handles.values())

def record_player_sessions(players, config):
    """Persist online sessions for tracked users."""
    players_by_handle = {
        player["name"].strip().casefold(): player
        for player in players
        if player.get("name", "").strip()
    }

    with get_postgres_connection(config) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT row_id, handle, last_seen
                FROM tesla.users
                ORDER BY row_id
                """
            )
            users = cursor.fetchall()
            cursor.execute(
                """
                SELECT row_id, user_row_id, duration_mins
                FROM tesla.sessions
                WHERE end_time IS NULL
                """
            )
            open_sessions = {
                user_row_id: (session_id, float(duration))
                for session_id, user_row_id, duration in cursor.fetchall()
            }
            cursor.execute("SELECT CURRENT_TIMESTAMP")
            checked_at = cursor.fetchone()[0]
            matched_players = {}

            for user_row_id, handle, last_seen in users:
                player = players_by_handle.get(handle.strip().casefold())
                active_session = open_sessions.get(user_row_id)

                if player is None:
                    if active_session is not None:
                        session_id, _ = active_session
                        cursor.execute(
                            """
                            UPDATE tesla.sessions
                            SET end_time = COALESCE(%s, %s)
                            WHERE row_id = %s AND end_time IS NULL
                            """,
                            (last_seen, checked_at, session_id),
                        )
                    continue

                observed_duration = float(player.get("duration", 0.0))
                if active_session is None:
                    updated_duration = observed_duration
                    cursor.execute(
                        """
                        INSERT INTO tesla.sessions (user_row_id, start_time, duration_mins)
                        VALUES (%s, %s, %s)
                        """,
                        (
                            user_row_id,
                            checked_at - timedelta(minutes=observed_duration),
                            observed_duration,
                        ),
                    )
                else:
                    session_id, stored_duration = active_session
                    elapsed_minutes = 0.0
                    if last_seen is not None:
                        elapsed_minutes = max(
                            0.0, (checked_at - last_seen).total_seconds() / 60.0
                        )
                    updated_duration = max(
                        stored_duration + elapsed_minutes, observed_duration
                    )
                    cursor.execute(
                        """
                        UPDATE tesla.sessions
                        SET duration_mins = %s
                        WHERE row_id = %s AND end_time IS NULL
                        """,
                        (updated_duration, session_id),
                    )

                player["duration"] = updated_duration
                matched_players.setdefault(handle.strip().casefold(), player)
                cursor.execute(
                    "UPDATE tesla.users SET last_seen = %s WHERE row_id = %s",
                    (checked_at, user_row_id),
                )
    return list(matched_players.values())

def display_players(players):
    """Print the list of active players in standard format."""
    print(f"\n{'Player Name':<25} | {'Status':<8} | {'Tracked (mins)':<15}")
    print("-" * 55)
    
    if not players:
        print("No players found in lobby or game.")
        return

    for p in players:
        print(f"{p['name']:<25} | {p['status']:<8} | {p['duration']:<15.2f}")
        
    print(f"\nTotal Players Tracked: {len(players)}")

def main():
    """Single execution run to fetch and display player statuses."""
    print(f"\n=== Generals Online Player Status [{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ===")
    try:
        config, configured_users = load_config()
        handles = get_tracked_handles(config, configured_users)
        players = fetch_and_parse_players(handles)
        matched_players = record_player_sessions(players, config)
        display_players(matched_players)
    except requests.RequestException as e:
        print(f"Error fetching data: {e}")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    main()