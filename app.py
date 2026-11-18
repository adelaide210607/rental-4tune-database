"""
app.py - Aplikasi web Rental Motor 4Tune (Flask + PostgreSQL)

Cara menjalankan:
    1. Buat database 'rental_4tune' di pgAdmin, jalankan schema.sql
    2. pip install -r requirements.txt
    3. Ubah DB_PASSWORD di bawah (atau set environment variable DB_PASSWORD)
    4. python app.py   ->  buka http://localhost:5000
"""
import os
from datetime import date, datetime
from decimal import Decimal

import psycopg2
import psycopg2.errors as pgerr
from psycopg2.extras import RealDictCursor
from flask import Flask, jsonify, request, send_from_directory
from flask.json.provider import DefaultJSONProvider

# ---------------------------------------------------------------------
# Konfigurasi database. JANGAN commit password asli ke GitHub.
# ---------------------------------------------------------------------
DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "port": os.environ.get("DB_PORT", "5432"),
    "dbname": os.environ.get("DB_NAME", "rental_4tune"),
    "user": os.environ.get("DB_USER", "postgres"),
    "password": os.environ.get("DB_PASSWORD", "password_anda"),
}


class JSONProvider(DefaultJSONProvider):
    """Mengubah Decimal, date, datetime ke JSON."""

    @staticmethod
    def default(o):
        if isinstance(o, Decimal):
            return float(o)
        if isinstance(o, datetime):
            return o.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(o, date):
            return o.isoformat()
        return DefaultJSONProvider.default(o)


app = Flask(__name__, static_folder="static", static_url_path="/static")
app.json = JSONProvider(app)


# ---------------------------------------------------------------------
# Helper database
# ---------------------------------------------------------------------
def run(sql, params=None, fetch="all"):
    """Jalankan satu query. fetch: 'all' | 'one' | None (tanpa hasil)."""
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        with conn:  # commit bila sukses, rollback bila error
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, params)
                if fetch == "all":
                    return cur.fetchall()
                if fetch == "one":
                    return cur.fetchone()
                return None
    finally:
        conn.close()


def clean(value):
    """Teks kosong dari form dianggap NULL."""
    if isinstance(value, str):
        value = value.strip()
        return value if value != "" else None
    return value


def body():
    data = request.get_json(silent=True) or {}
    return {k: clean(v) for k, v in data.items()}


def need(data, *fields):
    missing = [f for f in fields if data.get(f) is None]
    if missing:
        raise ValueError("Data wajib diisi: " + ", ".join(missing))


# ---------------------------------------------------------------------
# Penanganan error -> pesan yang mudah dibaca
# ---------------------------------------------------------------------
@app.errorhandler(ValueError)
def handle_value_error(e):
    return jsonify(error=str(e)), 400


@app.errorhandler(psycopg2.Error)
def handle_db_error(e):
    diag = getattr(e, "diag", None)
    constraint = getattr(diag, "constraint_name", None) or ""
    message = getattr(diag, "message_primary", None) or str(e)

    friendly = {
        "uq_sewa_aktif_per_penyewa": "Penyewa ini masih punya sewa aktif. Satu penyewa hanya boleh menyewa satu motor (BR-05).",
        "uq_sewa_aktif_per_motor": "Motor ini sedang disewa.",
        "ck_penyewa_angkatan": "Penyewa harus mahasiswa UKSW angkatan 2022 ke atas (BR-01).",
        "ck_penyewa_ktp": "No. KTP harus 16 digit angka.",
        "ck_penyewa_wa": "No. WhatsApp harus 10-15 digit angka.",
        "uq_penyewa_ktp": "No. KTP sudah terdaftar.",
        "uq_penyewa_nim": "NIM sudah terdaftar.",
        "uq_motor_stnk": "No. STNK sudah terdaftar.",
        "ck_bayar_jumlah": "Jumlah pembayaran harus lebih dari 0.",
        "ck_rusak_tanggal": "Tanggal selesai tidak boleh sebelum tanggal lapor.",
    }
    if constraint in friendly:
        message = friendly[constraint]
    elif isinstance(e, pgerr.UniqueViolation):
        message = "Data sudah ada (duplikat)."
    elif isinstance(e, pgerr.ForeignKeyViolation):
        message = "Data yang dirujuk tidak ditemukan."
    elif isinstance(e, pgerr.OperationalError):
        message = "Tidak bisa terhubung ke database. Periksa DB_CONFIG / password di app.py."
    return jsonify(error=message), 400


# ---------------------------------------------------------------------
# Halaman web
# ---------------------------------------------------------------------
@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# ---------------------------------------------------------------------
# API: dashboard dan laporan
# ---------------------------------------------------------------------
@app.get("/api/dashboard")
def dashboard():
    ringkas = run(
        """
        SELECT
          (SELECT COUNT(*) FROM motor WHERE status = 'tersedia')   AS motor_tersedia,
          (SELECT COUNT(*) FROM motor WHERE status = 'disewa')     AS motor_disewa,
          (SELECT COUNT(*) FROM motor WHERE status = 'diperbaiki') AS motor_diperbaiki,
          (SELECT COUNT(*) FROM penyewa)                           AS total_penyewa,
          (SELECT COALESCE(SUM(jumlah), 0) FROM pembayaran
             WHERE jenis IN ('sewa', 'dp')
               AND DATE_TRUNC('month', tgl_bayar) = DATE_TRUNC('month', CURRENT_DATE)) AS pendapatan_bulan_ini
        """,
        fetch="one",
    )
    return jsonify(
        ringkas=ringkas,
        status_motor=run("SELECT * FROM v_status_motor ORDER BY plat_nomor"),
        sewa_aktif=run("SELECT * FROM v_sewa_aktif ORDER BY tgl_mulai"),
    )


# ---------------------------------------------------------------------
# API: master data
# ---------------------------------------------------------------------
@app.get("/api/motor")
def list_motor():
    return jsonify(run("SELECT * FROM v_status_motor ORDER BY plat_nomor"))


@app.post("/api/motor")
def add_motor():
    d = body()
    need(d, "plat_nomor", "no_stnk", "tgl_pajak")
    run(
        "INSERT INTO motor (plat_nomor, no_stnk, tgl_pajak) VALUES (%s, %s, %s)",
        (d["plat_nomor"].upper(), d["no_stnk"], d["tgl_pajak"]),
        fetch=None,
    )
    return jsonify(ok=True), 201


@app.get("/api/penyewa")
def list_penyewa():
    return jsonify(run("SELECT * FROM penyewa ORDER BY id_penyewa"))


@app.post("/api/penyewa")
def add_penyewa():
    d = body()
    need(d, "nama", "no_wa", "alamat_kos", "no_ktp", "nim", "angkatan")
    run(
        """INSERT INTO penyewa (nama, no_wa, alamat_kos, no_ktp, nim, angkatan)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (d["nama"], d["no_wa"], d["alamat_kos"], d["no_ktp"], d["nim"], int(d["angkatan"])),
        fetch=None,
    )
    return jsonify(ok=True), 201


@app.put("/api/penyewa/<int:id_penyewa>/tertib")
def set_tertib(id_penyewa):
    d = body()
    need(d, "status_tertib")
    run(
        "UPDATE penyewa SET status_tertib = %s WHERE id_penyewa = %s",
        (d["status_tertib"], id_penyewa),
        fetch=None,
    )
    return jsonify(ok=True)


@app.get("/api/penjaga")
def list_penjaga():
    return jsonify(run("SELECT * FROM penjaga ORDER BY id_penjaga"))


@app.get("/api/tarif")
def list_tarif():
    return jsonify(run("SELECT * FROM tarif ORDER BY id_tarif"))


@app.get("/api/hitung")
def hitung():
    menit = request.args.get("menit", type=int)
    if menit is None or menit < 1:
        raise ValueError("Isi durasi dalam menit (minimal 1).")
    row = run("SELECT hitung_biaya_sewa(%s) AS biaya", (menit,), fetch="one")
    return jsonify(menit=menit, biaya=row["biaya"])


# ---------------------------------------------------------------------
# API: penyewaan
# ---------------------------------------------------------------------
@app.get("/api/sewa")
def list_sewa():
    return jsonify(run("SELECT * FROM v_riwayat_sewa ORDER BY id_sewa DESC"))


@app.post("/api/sewa")
def add_sewa():
    d = body()
    need(d, "id_penyewa", "plat_nomor", "id_penjaga")
    row = run(
        """INSERT INTO penyewaan (id_penyewa, plat_nomor, id_penjaga, identitas_ditahan)
           VALUES (%s, %s, %s, COALESCE(%s, 'KTP dan KTM')) RETURNING id_sewa""",
        (int(d["id_penyewa"]), d["plat_nomor"], int(d["id_penjaga"]), d.get("identitas_ditahan")),
        fetch="one",
    )
    return jsonify(row), 201


@app.post("/api/sewa/<int:id_sewa>/kembali")
def kembalikan(id_sewa):
    d = body()
    row = run(
        """UPDATE penyewaan
              SET tgl_kembali = COALESCE(%s::timestamp, CURRENT_TIMESTAMP)
            WHERE id_sewa = %s AND status_sewa = 'aktif'
        RETURNING id_sewa, durasi_menit, total_biaya""",
        (d.get("tgl_kembali"), id_sewa),
        fetch="one",
    )
    if row is None:
        return jsonify(error="Sewa tidak ditemukan atau sudah selesai."), 404
    return jsonify(row)


# ---------------------------------------------------------------------
# API: pembayaran
# ---------------------------------------------------------------------
@app.get("/api/pembayaran")
def list_pembayaran():
    return jsonify(
        run(
            """SELECT b.id_bayar, b.id_sewa, pe.nama AS penyewa, b.tgl_bayar,
                      b.jumlah, b.metode, b.jenis
                 FROM pembayaran b
                 JOIN penyewaan s ON s.id_sewa = b.id_sewa
                 JOIN penyewa pe  ON pe.id_penyewa = s.id_penyewa
                ORDER BY b.id_bayar DESC"""
        )
    )


@app.get("/api/status-pembayaran")
def status_pembayaran():
    return jsonify(run("SELECT * FROM v_status_pembayaran ORDER BY id_sewa DESC"))


@app.post("/api/pembayaran")
def add_pembayaran():
    d = body()
    need(d, "id_sewa", "jumlah")
    run(
        """INSERT INTO pembayaran (id_sewa, jumlah, metode, jenis)
           VALUES (%s, %s, COALESCE(%s, 'tunai'), COALESCE(%s, 'sewa'))""",
        (int(d["id_sewa"]), d["jumlah"], d.get("metode"), d.get("jenis")),
        fetch=None,
    )
    return jsonify(ok=True), 201


# ---------------------------------------------------------------------
# API: kerusakan
# ---------------------------------------------------------------------
@app.get("/api/kerusakan")
def list_kerusakan():
    return jsonify(run("SELECT * FROM v_kerusakan_selisih ORDER BY id_kerusakan DESC"))


@app.post("/api/kerusakan")
def add_kerusakan():
    d = body()
    need(d, "id_sewa", "deskripsi_part", "estimasi_biaya")
    jaminan = d.get("uang_jaminan") or 0
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        with conn:  # satu transaksi: kerusakan + pencatatan uang jaminan
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO kerusakan (id_sewa, deskripsi_part, estimasi_biaya, uang_jaminan)
                       VALUES (%s, %s, %s, %s)""",
                    (int(d["id_sewa"]), d["deskripsi_part"], d["estimasi_biaya"], jaminan),
                )
                if float(jaminan) > 0:
                    cur.execute(
                        """INSERT INTO pembayaran (id_sewa, jumlah, metode, jenis)
                           VALUES (%s, %s, COALESCE(%s, 'tunai'), 'uang_jaminan')""",
                        (int(d["id_sewa"]), jaminan, d.get("metode")),
                    )
    finally:
        conn.close()
    return jsonify(ok=True), 201


@app.put("/api/kerusakan/<int:id_kerusakan>")
def update_kerusakan(id_kerusakan):
    d = body()
    need(d, "biaya_nota")
    run(
        """UPDATE kerusakan
              SET biaya_nota = %s,
                  tgl_selesai = COALESCE(%s::date, CURRENT_DATE)
            WHERE id_kerusakan = %s""",
        (d["biaya_nota"], d.get("tgl_selesai"), id_kerusakan),
        fetch=None,
    )
    return jsonify(run("SELECT * FROM v_kerusakan_selisih WHERE id_kerusakan = %s", (id_kerusakan,), fetch="one"))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
