"""
Google Sheets Manager
======================
Modul untuk menyimpan dan membaca data nota bahan bangunan
dari Google Sheets menggunakan Service Account.
"""

import os
import json
import logging
from datetime import datetime
from typing import List, Dict, Any

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

# Scope yang dibutuhkan
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

# Nama sheet dan header kolom
SHEET_NAME = "Nota Bahan"
HEADERS = [
    "Timestamp",
    "Tanggal Nota",
    "No. Nota",
    "Supplier",
    "Nama Item",
    "Satuan",
    "Qty",
    "Harga Satuan",
    "Total",
    "Keterangan",
    "Subtotal Nota",
    "Total Keseluruhan",
    "Catatan Nota"
]

class SheetsManager:
    def __init__(self, spreadsheet_id: str):
        self.spreadsheet_id = spreadsheet_id
        self.service = self._build_service()
        self._ensure_sheet_exists()

    def _build_service(self):
        """Build Google Sheets service dari credentials."""
        # Coba dari environment variable dulu (JSON string)
        creds_json = os.environ.get("GOOGLE_CREDENTIALS_JSON")
        if creds_json:
            creds_dict = json.loads(creds_json)
            creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
        else:
            # Coba dari file
            creds_file = os.environ.get("GOOGLE_CREDENTIALS_FILE", "credentials.json")
            creds = Credentials.from_service_account_file(creds_file, scopes=SCOPES)

        return build("sheets", "v4", credentials=creds)

    def _ensure_sheet_exists(self):
        """Pastikan sheet 'Nota Bahan' ada dan punya header."""
        try:
            spreadsheet = self.service.spreadsheets().get(
                spreadsheetId=self.spreadsheet_id
            ).execute()

            # Cek apakah sheet sudah ada
            sheets = spreadsheet.get("sheets", [])
            sheet_names = [s["properties"]["title"] for s in sheets]

            if SHEET_NAME not in sheet_names:
                # Buat sheet baru
                self.service.spreadsheets().batchUpdate(
                    spreadsheetId=self.spreadsheet_id,
                    body={
                        "requests": [{
                            "addSheet": {
                                "properties": {"title": SHEET_NAME}
                            }
                        }]
                    }
                ).execute()
                logger.info(f"Sheet '{SHEET_NAME}' berhasil dibuat.")

            # Cek apakah header sudah ada
            result = self.service.spreadsheets().values().get(
                spreadsheetId=self.spreadsheet_id,
                range=f"{SHEET_NAME}!A1:M1"
            ).execute()

            existing = result.get("values", [])
            if not existing or existing[0] != HEADERS:
                # Tulis header
                self.service.spreadsheets().values().update(
                    spreadsheetId=self.spreadsheet_id,
                    range=f"{SHEET_NAME}!A1",
                    valueInputOption="RAW",
                    body={"values": [HEADERS]}
                ).execute()
                self._format_header()
                logger.info("Header berhasil ditulis.")

        except HttpError as e:
            logger.error(f"Error ensure sheet: {e}")
            raise

    def _format_header(self):
        """Format baris header agar bold dan berwarna."""
        try:
            # Dapatkan sheet ID
            spreadsheet = self.service.spreadsheets().get(
                spreadsheetId=self.spreadsheet_id
            ).execute()
            sheet_id = None
            for s in spreadsheet["sheets"]:
                if s["properties"]["title"] == SHEET_NAME:
                    sheet_id = s["properties"]["sheetId"]
                    break

            if sheet_id is None:
                return

            self.service.spreadsheets().batchUpdate(
                spreadsheetId=self.spreadsheet_id,
                body={
                    "requests": [
                        {
                            "repeatCell": {
                                "range": {
                                    "sheetId": sheet_id,
                                    "startRowIndex": 0,
                                    "endRowIndex": 1
                                },
                                "cell": {
                                    "userEnteredFormat": {
                                        "backgroundColor": {"red": 0.18, "green": 0.42, "blue": 0.71},
                                        "textFormat": {
                                            "bold": True,
                                            "foregroundColor": {"red": 1, "green": 1, "blue": 1}
                                        }
                                    }
                                },
                                "fields": "userEnteredFormat(backgroundColor,textFormat)"
                            }
                        },
                        {
                            "autoResizeDimensions": {
                                "dimensions": {
                                    "sheetId": sheet_id,
                                    "dimension": "COLUMNS",
                                    "startIndex": 0,
                                    "endIndex": len(HEADERS)
                                }
                            }
                        }
                    ]
                }
            ).execute()
        except Exception as e:
            logger.warning(f"Format header warning: {e}")

    def save_nota(self, data: dict) -> int:
        """
        Simpan semua item dari satu nota ke Sheets.
        Returns jumlah baris yang ditambahkan.
        """
        items = data.get("items", [])
        if not items:
            return 0

        timestamp       = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        tanggal_nota    = data.get("tanggal", "")
        nomor_nota      = data.get("nomor_nota", "")
        supplier        = data.get("supplier", "")
        subtotal        = data.get("subtotal", 0) or 0
        total_kes       = data.get("total_keseluruhan", 0) or 0
        catatan         = data.get("catatan", "")

        rows = []
        for i, item in enumerate(items):
            row = [
                timestamp,
                tanggal_nota,
                nomor_nota,
                supplier,
                item.get("nama_item", ""),
                item.get("satuan", ""),
                item.get("qty", 0),
                item.get("harga_satuan", 0),
                item.get("total", 0),
                item.get("keterangan", ""),
                # Hanya isi info nota di baris pertama agar tidak redundan
                subtotal if i == 0 else "",
                total_kes if i == 0 else "",
                catatan if i == 0 else ""
            ]
            rows.append(row)

        try:
            self.service.spreadsheets().values().append(
                spreadsheetId=self.spreadsheet_id,
                range=f"{SHEET_NAME}!A:M",
                valueInputOption="USER_ENTERED",
                insertDataOption="INSERT_ROWS",
                body={"values": rows}
            ).execute()

            logger.info(f"Berhasil simpan {len(rows)} baris ke Sheets.")
            return len(rows)

        except HttpError as e:
            logger.error(f"Error save_nota: {e}")
            raise

    def get_recent(self, n: int = 10) -> List[Dict]:
        """Ambil n baris terakhir dari sheet."""
        try:
            result = self.service.spreadsheets().values().get(
                spreadsheetId=self.spreadsheet_id,
                range=f"{SHEET_NAME}!A:M"
            ).execute()

            values = result.get("values", [])
            if len(values) <= 1:
                return []  # Hanya header atau kosong

            data_rows = values[1:]  # Skip header
            recent    = data_rows[-n:]

            keys = ["timestamp", "tanggal", "nomor_nota", "supplier",
                    "nama_item", "satuan", "qty", "harga_satuan",
                    "total", "keterangan", "subtotal", "total_keseluruhan", "catatan"]

            result_list = []
            for row in recent:
                d = {}
                for i, key in enumerate(keys):
                    d[key] = row[i] if i < len(row) else ""
                result_list.append(d)

            return list(reversed(result_list))  # Terbaru di atas

        except HttpError as e:
            logger.error(f"Error get_recent: {e}")
            raise

    def get_rekap(self) -> Dict[str, float]:
        """Rekap total per supplier."""
        try:
            result = self.service.spreadsheets().values().get(
                spreadsheetId=self.spreadsheet_id,
                range=f"{SHEET_NAME}!A:M"
            ).execute()

            values = result.get("values", [])
            if len(values) <= 1:
                return {}

            rekap = {}
            for row in values[1:]:
                supplier = row[3] if len(row) > 3 else "Tidak Diketahui"
                total    = float(row[8]) if len(row) > 8 and row[8] else 0
                if not supplier:
                    supplier = "Tidak Diketahui"
                rekap[supplier] = rekap.get(supplier, 0) + total

            return dict(sorted(rekap.items(), key=lambda x: x[1], reverse=True))

        except HttpError as e:
            logger.error(f"Error get_rekap: {e}")
            raise

    def delete_last_row(self) -> bool:
        """Hapus baris terakhir dari sheet."""
        try:
            result = self.service.spreadsheets().values().get(
                spreadsheetId=self.spreadsheet_id,
                range=f"{SHEET_NAME}!A:A"
            ).execute()

            values = result.get("values", [])
            if len(values) <= 1:
                return False

            last_row = len(values)

            # Dapatkan sheet ID
            spreadsheet = self.service.spreadsheets().get(
                spreadsheetId=self.spreadsheet_id
            ).execute()
            sheet_id = None
            for s in spreadsheet["sheets"]:
                if s["properties"]["title"] == SHEET_NAME:
                    sheet_id = s["properties"]["sheetId"]
                    break

            self.service.spreadsheets().batchUpdate(
                spreadsheetId=self.spreadsheet_id,
                body={
                    "requests": [{
                        "deleteDimension": {
                            "range": {
                                "sheetId": sheet_id,
                                "dimension": "ROWS",
                                "startIndex": last_row - 1,
                                "endIndex": last_row
                            }
                        }
                    }]
                }
            ).execute()

            return True

        except HttpError as e:
            logger.error(f"Error delete_last_row: {e}")
            raise
