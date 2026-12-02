"""Writes the daily scripts to a Google Sheet, using a Google service account.

Setup (once): create a service account in Google Cloud with the Google Sheets API
enabled, save its JSON key as config/google_service_account.json, and share the
Google Sheet with the service account's e-mail address as Editor."""
from __future__ import annotations

import json
import os
import re

import gspread

from .config import CONFIG_DIR

SCRIPT_HEADERS = [
    "Run", "#", "Type", "Thumbnail title", "Voice-over script", "Visual notes",
    "Words", "Est. seconds", "Stance", "Headline", "Source", "Source URL",
    "Published (IST)", "Summary", "Evidence", "Needs fact check", "Risk flags",
    "Story ID", "Script ID", "Review status", "Reviewer", "Reviewer notes",
]
TOPIC_HEADERS = [
    "Generated (IST)", "Topic", "#", "Type", "Angle", "Thumbnail title",
    "Voice-over script", "Visual notes", "Words", "Est. seconds", "Sources",
    "Facts used", "Stance", "Needs fact check", "Risk flags", "Review status",
    "Reviewer", "Reviewer notes",
]
LOG_HEADERS = [
    "Run", "Started (IST)", "Finished (IST)", "Status", "New stories",
    "Stories analysed", "Scripts sent", "Notes",
]


class SheetError(Exception):
    """The Google Sheet could not be reached; the message says how to fix it."""


def _spreadsheet_key(value: str) -> str:
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", value)
    return match.group(1) if match else value.strip()


class SheetWriter:
    def __init__(self, sheet_cfg: dict, client=None):
        self.cfg = sheet_cfg
        self.robot_email = "the service account"
        # In the cloud (GitHub Actions) the link and the key come from secrets.
        key = _spreadsheet_key(os.environ.get("GOOGLE_SHEET_URL")
                               or sheet_cfg.get("spreadsheet") or "")
        if not key:
            raise SheetError("No Google Sheet is set. Put its link in config/settings.yaml "
                             "under google_sheet: spreadsheet.")
        key_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        if client is None and key_json:
            try:
                info = json.loads(key_json)
            except ValueError as exc:
                raise SheetError("GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON. Paste the "
                                 "whole key file into the secret.") from exc
            self.robot_email = info.get("client_email", "the service account")
            client = gspread.service_account_from_dict(info)
        elif client is None:
            cred_path = CONFIG_DIR / sheet_cfg.get("credentials_file",
                                                   "google_service_account.json")
            if not cred_path.exists():
                raise SheetError(f"Google key file not found: {cred_path}. See README, "
                                 "'Google Sheet setup'.")
            self.robot_email = json.loads(cred_path.read_text(encoding="utf-8")).get(
                "client_email", "the service account")
            client = gspread.service_account(filename=str(cred_path))
        try:
            self.book = client.open_by_key(key)
        except gspread.exceptions.SpreadsheetNotFound as exc:
            raise SheetError(f"Google Sheet not found or not shared. Share the sheet with "
                             f"{self.robot_email} as Editor.") from exc
        except gspread.exceptions.APIError as exc:
            raise SheetError(f"Google Sheets error: {exc}") from exc

    def _tab(self, title: str, headers: list[str]):
        try:
            ws = self.book.worksheet(title)
        except gspread.exceptions.WorksheetNotFound:
            ws = self.book.add_worksheet(title=title, rows=1000, cols=len(headers))
        if ws.row_values(1) != headers:
            ws.update([headers], "A1")
            ws.freeze(rows=1)
            ws.format("1:1", {"textFormat": {"bold": True},
                              "backgroundColor": {"red": 0.85, "green": 0.9, "blue": 0.97}})
        return ws

    def add_scripts(self, rows: list[list]) -> None:
        """Inserts today's scripts directly under the header, so the newest day is on top."""
        if rows:
            ws = self._tab(self.cfg.get("scripts_tab", "Daily Scripts"), SCRIPT_HEADERS)
            ws.insert_rows(rows, row=2)

    def add_topic_scripts(self, rows: list[list]) -> None:
        """Trending-topic scripts from the dashboard, newest on top."""
        if rows:
            ws = self._tab(self.cfg.get("topic_tab", "Topic Scripts"), TOPIC_HEADERS)
            ws.insert_rows(rows, row=2)

    def read_tab(self, title: str) -> list[dict]:
        """All rows of a tab as dicts keyed by the header row ([] if the tab is missing)."""
        try:
            values = self.book.worksheet(title).get_all_values()
        except gspread.exceptions.WorksheetNotFound:
            return []
        if not values:
            return []
        head = values[0]
        return [dict(zip(head, row + [""] * (len(head) - len(row)))) for row in values[1:]
                if any(cell.strip() for cell in row)]

    def add_log(self, row: list) -> None:
        ws = self._tab(self.cfg.get("log_tab", "Run Log"), LOG_HEADERS)
        ws.insert_rows([row], row=2)

    @property
    def url(self) -> str:
        return self.book.url
