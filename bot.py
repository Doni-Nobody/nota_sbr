"""
Nota Bahan Bangunan Bot
========================
Telegram bot yang membaca nota bahan bangunan (teks/foto)
menggunakan Claude Vision, lalu menyimpan ke Google Sheets.
"""

import os
import io
import json
import logging
import base64
import asyncio
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, filters, ContextTypes
)
import anthropic
from sheets import SheetsManager

# ─── Logging ────────────────────────────────────────────────────────────────
logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ─── Init ────────────────────────────────────────────────────────────────────
TELEGRAM_TOKEN  = os.environ["TELEGRAM_BOT_TOKEN"]
ANTHROPIC_KEY   = os.environ["ANTHROPIC_API_KEY"]
SPREADSHEET_ID  = os.environ["GOOGLE_SPREADSHEET_ID"]

claude  = anthropic.Anthropic(api_key=ANTHROPIC_KEY)
sheets  = SheetsManager(SPREADSHEET_ID)

# ─── Prompt ──────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """Kamu adalah asisten analisa nota/struk bahan bangunan untuk kontraktor Indonesia.

Tugas kamu: ekstrak semua item dari nota/struk bahan bangunan dan kembalikan HANYA JSON valid.

Format JSON yang harus dikembalikan:
{
  "supplier": "nama toko/supplier (string, kosong jika tidak ada)",
  "tanggal": "tanggal nota format YYYY-MM-DD (string, kosong jika tidak ada)",
  "nomor_nota": "nomor nota/invoice (string, kosong jika tidak ada)",
  "items": [
    {
      "nama_item": "nama bahan bangunan",
      "satuan": "unit/pcs/m/m2/m3/kg/zak/lbr/btg/dll",
      "qty": 0.0,
      "harga_satuan": 0,
      "total": 0,
      "keterangan": "catatan tambahan jika ada"
    }
  ],
  "subtotal": 0,
  "diskon": 0,
  "total_keseluruhan": 0,
  "catatan": "catatan umum dari nota jika ada"
}

Aturan penting:
- Kembalikan HANYA JSON, tanpa penjelasan apapun
- Angka tanpa titik ribuan, tanpa Rp prefix
- Jika ada informasi yang tidak jelas, isi dengan nilai kosong atau 0
- Satuan dalam bahasa Indonesia (pcs, unit, m, m2, m3, kg, zak, lbr, btg, roll, set, dll)
- Nama item dalam huruf normal (bukan caps semua)
"""

# ─── Helpers ─────────────────────────────────────────────────────────────────

def format_rupiah(angka: float) -> str:
    """Format angka ke Rupiah."""
    try:
        return f"Rp {int(angka):,}".replace(",", ".")
    except:
        return f"Rp {angka}"

def parse_nota_text(teks: str) -> dict:
    """Analisa nota dari teks biasa."""
    response = claude.messages.create(
        model="claude-opus-4-5",
        max_tokens=2000,
        system=SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": f"Analisa nota bahan bangunan berikut:\n\n{teks}"
        }]
    )
    raw = response.content[0].text.strip()
    # Bersihkan jika ada backtick
    raw = raw.replace("```json", "").replace("```", "").strip()
    return json.loads(raw)

def parse_nota_image(image_bytes: bytes, mime_type: str = "image/jpeg") -> dict:
    """Analisa nota dari gambar menggunakan Claude Vision."""
    b64_image = base64.standard_b64encode(image_bytes).decode("utf-8")
    response = claude.messages.create(
        model="claude-opus-4-5",
        max_tokens=2000,
        system=SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": mime_type,
                        "data": b64_image
                    }
                },
                {
                    "type": "text",
                    "text": "Analisa nota bahan bangunan dalam gambar ini. Ekstrak semua item dengan lengkap."
                }
            ]
        }]
    )
    raw = response.content[0].text.strip()
    raw = raw.replace("```json", "").replace("```", "").strip()
    return json.loads(raw)

def build_summary_text(data: dict) -> str:
    """Buat pesan ringkasan nota yang rapi."""
    lines = ["📋 *HASIL ANALISA NOTA*\n"]
    
    if data.get("supplier"):
        lines.append(f"🏪 *Supplier:* {data['supplier']}")
    if data.get("tanggal"):
        lines.append(f"📅 *Tanggal:* {data['tanggal']}")
    if data.get("nomor_nota"):
        lines.append(f"🔢 *No. Nota:* {data['nomor_nota']}")
    
    lines.append(f"\n{'─'*30}")
    lines.append(f"*DAFTAR ITEM ({len(data.get('items', []))} item):*\n")
    
    for i, item in enumerate(data.get("items", []), 1):
        nama    = item.get("nama_item", "-")
        qty     = item.get("qty", 0)
        satuan  = item.get("satuan", "pcs")
        harga   = item.get("harga_satuan", 0)
        total   = item.get("total", 0)
        
        lines.append(
            f"*{i}. {nama}*\n"
            f"   {qty} {satuan} × {format_rupiah(harga)} = *{format_rupiah(total)}*"
        )
        if item.get("keterangan"):
            lines.append(f"   _{item['keterangan']}_")
    
    lines.append(f"\n{'─'*30}")
    
    if data.get("subtotal") and data["subtotal"] != data.get("total_keseluruhan"):
        lines.append(f"Subtotal: {format_rupiah(data['subtotal'])}")
    if data.get("diskon"):
        lines.append(f"Diskon: -{format_rupiah(data['diskon'])}")
    
    total_akhir = data.get("total_keseluruhan", 0) or data.get("subtotal", 0)
    lines.append(f"💰 *TOTAL: {format_rupiah(total_akhir)}*")
    
    if data.get("catatan"):
        lines.append(f"\n📝 _{data['catatan']}_")
    
    return "\n".join(lines)

# ─── Handlers ────────────────────────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    teks = (
        "👷 *Bot Nota Bahan Bangunan*\n\n"
        "Kirimkan nota bahan bangunan kamu dengan cara:\n\n"
        "📷 *Foto nota* — langsung kirim foto struk/nota\n"
        "📝 *Ketik nota* — ketik atau paste isi nota\n\n"
        "Bot akan otomatis membaca, menganalisa, dan menyimpan ke Google Sheets.\n\n"
        "Perintah:\n"
        "/start — tampilkan pesan ini\n"
        "/lihat — lihat data terbaru di Sheets\n"
        "/rekap — rekap total pembelian\n"
        "/hapus\\_terakhir — hapus entry terakhir"
    )
    await update.message.reply_text(teks, parse_mode="Markdown")

async def cmd_lihat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Tampilkan 5 transaksi terakhir dari Sheets."""
    await update.message.reply_text("⏳ Mengambil data dari Google Sheets...")
    try:
        rows = sheets.get_recent(10)
        if not rows:
            await update.message.reply_text("📭 Belum ada data tersimpan.")
            return
        
        lines = ["📊 *10 ITEM TERAKHIR:*\n"]
        for r in rows:
            lines.append(
                f"• {r.get('tanggal','-')} | {r.get('supplier','-')}\n"
                f"  {r.get('nama_item','-')} — {r.get('qty','-')} {r.get('satuan','-')}\n"
                f"  *{format_rupiah(float(r.get('total',0)))}*\n"
            )
        await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")

async def cmd_rekap(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Rekap total pembelian per supplier."""
    await update.message.reply_text("⏳ Menghitung rekap...")
    try:
        rekap = sheets.get_rekap()
        if not rekap:
            await update.message.reply_text("📭 Belum ada data.")
            return
        
        lines = ["📈 *REKAP TOTAL PEMBELIAN:*\n"]
        grand_total = 0
        for supplier, total in rekap.items():
            lines.append(f"🏪 {supplier}: *{format_rupiah(total)}*")
            grand_total += total
        lines.append(f"\n💰 *GRAND TOTAL: {format_rupiah(grand_total)}*")
        await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")

async def cmd_hapus_terakhir(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Hapus baris terakhir dari Sheets."""
    try:
        deleted = sheets.delete_last_row()
        if deleted:
            await update.message.reply_text("✅ Baris terakhir berhasil dihapus.")
        else:
            await update.message.reply_text("📭 Tidak ada data untuk dihapus.")
    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Proses nota dalam bentuk teks."""
    teks = update.message.text.strip()
    if len(teks) < 10:
        return  # Terlalu pendek, abaikan

    msg = await update.message.reply_text("🔍 Menganalisa nota teks...")

    try:
        data = parse_nota_text(teks)
        summary = build_summary_text(data)
        
        # Simpan ke Sheets
        jumlah = sheets.save_nota(data)
        
        await msg.edit_text(
            summary + f"\n\n✅ *{jumlah} item tersimpan ke Google Sheets!*",
            parse_mode="Markdown"
        )
    except json.JSONDecodeError as e:
        await msg.edit_text(f"⚠️ Gagal parse nota. Pastikan format nota cukup jelas.\n\nError: {e}")
    except Exception as e:
        logger.error(f"handle_text error: {e}", exc_info=True)
        await msg.edit_text(f"❌ Terjadi kesalahan: {e}")

async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Proses nota dalam bentuk foto."""
    msg = await update.message.reply_text("📸 Membaca gambar nota...")

    try:
        # Ambil foto resolusi tertinggi
        photo = update.message.photo[-1]
        file  = await context.bot.get_file(photo.file_id)
        
        buf = io.BytesIO()
        await file.download_to_memory(buf)
        image_bytes = buf.getvalue()

        await msg.edit_text("🤖 Menganalisa isi nota dengan AI...")
        
        data    = parse_nota_image(image_bytes, "image/jpeg")
        summary = build_summary_text(data)
        
        # Simpan ke Sheets
        jumlah = sheets.save_nota(data)
        
        await msg.edit_text(
            summary + f"\n\n✅ *{jumlah} item tersimpan ke Google Sheets!*",
            parse_mode="Markdown"
        )
    except json.JSONDecodeError:
        await msg.edit_text(
            "⚠️ Gagal membaca nota dari gambar.\n\n"
            "Tips:\n• Pastikan foto terang dan jelas\n"
            "• Tulisan harus terbaca dengan baik\n"
            "• Coba foto ulang dengan pencahayaan lebih baik"
        )
    except Exception as e:
        logger.error(f"handle_photo error: {e}", exc_info=True)
        await msg.edit_text(f"❌ Terjadi kesalahan: {e}")

async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Proses jika user kirim foto sebagai dokumen/file."""
    doc = update.message.document
    if not doc.mime_type or not doc.mime_type.startswith("image/"):
        await update.message.reply_text("⚠️ Hanya file gambar yang didukung (jpg, png, webp).")
        return

    msg = await update.message.reply_text("📂 Membaca file gambar nota...")

    try:
        file = await context.bot.get_file(doc.file_id)
        buf  = io.BytesIO()
        await file.download_to_memory(buf)
        image_bytes = buf.getvalue()

        await msg.edit_text("🤖 Menganalisa isi nota dengan AI...")

        data    = parse_nota_image(image_bytes, doc.mime_type)
        summary = build_summary_text(data)
        jumlah  = sheets.save_nota(data)

        await msg.edit_text(
            summary + f"\n\n✅ *{jumlah} item tersimpan ke Google Sheets!*",
            parse_mode="Markdown"
        )
    except Exception as e:
        logger.error(f"handle_document error: {e}", exc_info=True)
        await msg.edit_text(f"❌ Terjadi kesalahan: {e}")

# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()

    app.add_handler(CommandHandler("start",          cmd_start))
    app.add_handler(CommandHandler("lihat",          cmd_lihat))
    app.add_handler(CommandHandler("rekap",          cmd_rekap))
    app.add_handler(CommandHandler("hapus_terakhir", cmd_hapus_terakhir))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.PHOTO,                   handle_photo))
    app.add_handler(MessageHandler(filters.Document.IMAGE,          handle_document))

    logger.info("✅ Bot berjalan...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
