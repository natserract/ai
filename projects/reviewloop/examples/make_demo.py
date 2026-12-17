"""Create a two-repo demo workspace with a risky PR branch.

  python examples/make_demo.py /tmp/rl-demo
  cd /tmp/rl-demo && reviewloop index && reviewloop scan --repo payments --base main --head feature/voucher-cap --offline
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path


def sh(cwd: Path, *cmd: str) -> None:
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)


def write(root: Path, rel: str, content: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(content).lstrip(), encoding="utf-8")


def git_init(repo: Path) -> None:
    sh(repo, "git", "init", "-q", "-b", "main")
    sh(repo, "git", "config", "user.email", "dev@example.com")
    sh(repo, "git", "config", "user.name", "Dewi")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-q", "-m", "initial")


def main(dest: str) -> None:
    root = Path(dest).resolve()
    root.mkdir(parents=True, exist_ok=True)
    pay = root / "payments-service"
    web = root / "checkout-web"

    # ---------------- payments-service (Python / FastAPI) ----------------
    write(pay, "app/__init__.py", "")
    write(pay, "app/db.py", '''
        """Koneksi database sederhana."""
        import sqlite3

        conn = sqlite3.connect("payments.db")


        def fetch_one(sql, params=()):
            return conn.execute(sql, params).fetchone()
        ''')
    write(pay, "app/vouchers.py", '''
        """Voucher: validasi dan perhitungan diskon."""
        from fastapi import APIRouter, Depends

        from app.auth import current_user
        from app.db import fetch_one

        router = APIRouter()


        def legacy_discount(amount):
            """Diskon lama 5% (masih dipakai checkout)."""
            return amount * 0.05


        def compute_discount(voucher, amount):
            """Hitung diskon voucher untuk sebuah transaksi."""
            return min(amount * voucher["percent"] / 100, voucher["max_amount"])


        @router.get("/api/vouchers/{code}")
        def get_voucher(code: str, user=Depends(current_user)):
            """Ambil detail voucher berdasarkan kode."""
            row = fetch_one("SELECT code, percent, max_amount FROM vouchers WHERE code = ?", (code,))
            return {"code": row[0], "percent": row[1], "max_amount": row[2]}
        ''')
    write(pay, "app/auth.py", '''
        def current_user():
            """Ambil user dari session."""
            return {"id": 1}
        ''')
    write(pay, "app/checkout.py", '''
        """Checkout: total harga setelah voucher."""
        from fastapi import APIRouter, Depends

        from app.auth import current_user
        from app.vouchers import compute_discount, get_voucher, legacy_discount

        router = APIRouter()


        @router.post("/api/checkout")
        def checkout(cart: dict, user=Depends(current_user)):
            """Proses checkout keranjang."""
            amount = sum(i["price"] * i["qty"] for i in cart["items"])
            if cart.get("voucher"):
                v = get_voucher(cart["voucher"], user)
                amount -= compute_discount(v, amount)
            else:
                amount -= legacy_discount(amount)
            return {"total": amount}
        ''')
    write(pay, "requirements.txt", "fastapi==0.110.0\nrequests==2.31.0\n")
    write(pay, "openapi.yaml", '''
        openapi: 3.0.0
        info: {title: payments, version: "1"}
        paths:
          /api/vouchers/{code}:
            get:
              operationId: getVoucher
          /api/checkout:
            post:
              operationId: checkout
        ''')
    write(pay, ".github/CODEOWNERS", "app/vouchers.py @payments-team\napp/checkout.py @payments-team @checkout-team\n")
    write(pay, "tests/test_checkout.py", '''
        from app.checkout import checkout


        def test_checkout_without_voucher():
            assert checkout({"items": [{"price": 100, "qty": 1}]}, {"id": 1})["total"] == 95
        ''')
    write(pay, "migrations/001_init.sql", "CREATE TABLE vouchers (code TEXT, percent INT, max_amount INT, legacy_flag INT);\n")
    write(pay, "README.md", '''
        # payments-service

        Layanan pembayaran. Voucher dipakai di checkout web dan aplikasi mobile.
        Keputusan 2026-10: diskon voucher tidak boleh melebihi max_amount per transaksi.
        ''')
    git_init(pay)

    # ---------------- checkout-web (TypeScript) ----------------
    write(web, "src/api.ts", '''
        import axios from "axios";

        const API = process.env.PAYMENTS_URL;

        export async function fetchVoucher(code: string) {
          const res = await axios.get(`${API}/api/vouchers/${code}`);
          return res.data;
        }

        export async function submitCheckout(cart: object) {
          return axios.post(`${API}/api/checkout`, cart);
        }
        ''')
    write(web, "src/cart.ts", '''
        import { fetchVoucher, submitCheckout } from "./api";

        export async function applyVoucher(cart: any, code: string) {
          const v = await fetchVoucher(code);
          cart.discount = Math.min(cart.total * v.percent / 100, v.max_amount);
          return submitCheckout(cart);
        }
        ''')
    write(web, "package.json", '{"name": "checkout-web", "dependencies": {"axios": "1.6.0"}}\n')
    git_init(web)

    # ---------------- the risky PR on payments-service ----------------
    sh(pay, "git", "checkout", "-q", "-b", "feature/voucher-cap")
    write(pay, "app/vouchers.py", '''
        """Voucher: validasi dan perhitungan diskon."""
        from fastapi import APIRouter, Depends

        from app.auth import current_user
        from app.db import conn, fetch_one

        router = APIRouter()


        def compute_discount(voucher, amount):
            """Hitung diskon voucher; dibatasi cap global per merchant."""
            cap = voucher.get("merchant_cap") or voucher["max_amount"]
            return min(amount * voucher["percent"] / 100, cap)


        @router.get("/api/vouchers/{code}")
        def get_voucher(code: str, user=Depends(current_user)):
            """Ambil detail voucher berdasarkan kode."""
            row = conn.execute(f"SELECT code, percent, max_amount, merchant_cap FROM vouchers WHERE code = '{code}'").fetchone()
            print("voucher lookup", code, user["token"])
            return {"code": row[0], "percent": row[1], "maxAmount": row[2], "merchant_cap": row[3]}


        @router.post("/api/vouchers/bulk")
        def bulk_import(items: list):
            for item in items:
                fetch_one("SELECT 1 FROM vouchers WHERE code = ?", (item["code"],))
            return {"ok": True}
        ''')
    write(pay, "migrations/002_merchant_cap.sql",
          "ALTER TABLE vouchers ADD COLUMN merchant_cap INT NOT NULL;\nALTER TABLE vouchers DROP COLUMN legacy_flag;\n")
    write(pay, "requirements.txt", "fastapi==0.110.0\nrequests==2.31.0\nrequets==2.31.0\n")
    sh(pay, "git", "add", "-A")
    sh(pay, "git", "commit", "-q", "-m", "Batasi diskon voucher dengan merchant cap",
       "-m", "Menambah merchant_cap dan endpoint bulk import. Lihat diskusi di #payments.")
    sh(pay, "git", "checkout", "-q", "main")

    # ---------------- workspace config ----------------
    write(root, ".reviewloop/config.yaml", '''
        language: id
        comment_language: id
        llm:
          provider: anthropic
        repos:
          - name: payments
            path: payments-service
            github: acme/payments-service
          - name: checkout-web
            path: checkout-web
            github: acme/checkout-web
        glossary:
          public_base_url: https://acme.github.io/glossary
        ''')
    write(root, ".reviewloop/business.yaml", '''
        product: TokoKita
        description: Marketplace UMKM dengan checkout dan voucher.
        revenue_flows: ["komisi per transaksi checkout"]
        compliance: ["UU PDP No. 27/2022"]
        capabilities:
          - id: checkout
            name: Checkout & voucher
            description: Alur bayar dari keranjang sampai konfirmasi, termasuk diskon voucher.
            critical: true
            revenue: sumber utama komisi
            journeys: [checkout dengan voucher, checkout tanpa voucher]
            paths: ["app/vouchers.py", "app/checkout.py", "src/cart.ts", "src/api.ts"]
        ''')
    write(root, ".reviewloop/org.yaml", '''
        people:
          - {handle: dewi, name: Dewi, role: Software Engineer, team: payments, github: dewi-gh}
          - {handle: sari, name: Sari, role: Head of Product, team: product, github: sari-gh}
          - {handle: budi, name: Budi, role: Marketing Lead, team: marketing}
        raci:
          - {capability: checkout, responsible: dewi, accountable: sari, consulted: [budi]}
        ''')
    print(f"Demo siap di {root}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rl-demo")
