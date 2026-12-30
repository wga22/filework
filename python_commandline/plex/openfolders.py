import argparse
import csv
import os
import subprocess
import time
import tkinter as tk
from tkinter import filedialog


def open_unique_folders(csv_path):
    opened_folders = set()

    with open(csv_path, newline="", encoding="utf-8-sig") as csv_file:
        for row in csv.reader(csv_file, skipinitialspace=True):
            if not row:
                continue

            file_path = row[0].strip()
            if not file_path.lower().endswith(".mp3"):
                continue
            file_path = os.path.normpath(file_path)
            folder = os.path.dirname(file_path)
            if not folder:
                continue

            folder_key = os.path.normcase(os.path.abspath(folder))
            if folder_key in opened_folders:
                continue
            opened_folders.add(folder_key)
            print(f"Opening folder: {folder}")
            subprocess.Popen(["explorer.exe", "/select,", file_path])
            time.sleep(4)

    return len(opened_folders)


def choose_csv_file():
    root = tk.Tk()
    root.withdraw()
    try:
        return filedialog.askopenfilename(
            title="Select a CSV file",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
    finally:
        root.destroy()


def main():
    parser = argparse.ArgumentParser(
        description="Open each unique folder containing an MP3 path in the CSV's first column."
    )
    parser.add_argument("csv_file", nargs="?", help="CSV file to read")
    args = parser.parse_args()
    HARDCODED_CSV_PATH = "C:/work/music/utils/music_cleantitles/music_title_skipped_20261218_202002.csv"  # Replace with your actual path
    csv_file = HARDCODED_CSV_PATH or args.csv_file or choose_csv_file()
    if not csv_file:
        print("No CSV file selected; exiting.")
        return

    count = open_unique_folders(csv_file)
    print(f"Opened {count} unique folder(s).")


if __name__ == "__main__":
    main()
