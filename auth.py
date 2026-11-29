"""Kullanıcı yönetimi, parola hash, RBAC."""
from __future__ import annotations
import hashlib
import hmac
import json
import bcrypt
import streamlit as st
from datetime import datetime
import pandas as pd
from db import load_data, save_data, append_row
from constants import YETKI


# Eski sürüm: sabit tuzlu tek tur SHA-256. Yalnızca mevcut hash'leri
# doğrulamak için tutuluyor; başarılı girişte bcrypt'e yükseltilir.
LEGACY_SALT = "tknk_op_sys_v1"
VARSAYILAN_ADMIN_SIFRE = "admin123"
MIN_SIFRE_UZUNLUK = 8


def _legacy_hash(pw: str) -> str:
    return hashlib.sha256((LEGACY_SALT + pw).encode("utf-8")).hexdigest()


def _pw_bytes(pw: str) -> bytes:
    # bcrypt en fazla 72 byte işler; açıkça kesiyoruz ki hash ve doğrulama tutarlı olsun.
    return pw.encode("utf-8")[:72]


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(_pw_bytes(pw), bcrypt.gensalt(rounds=12)).decode("ascii")


def is_legacy_hash(h: str) -> bool:
    return not str(h).startswith("$2")


def verify_password(pw: str, h: str) -> bool:
    h = str(h or "")
    if not h:
        return False
    if is_legacy_hash(h):
        return hmac.compare_digest(_legacy_hash(pw), h)
    try:
        return bcrypt.checkpw(_pw_bytes(pw), h.encode("ascii"))
    except ValueError:
        return False


def sifre_kontrol(pw: str) -> str | None:
    """Şifre politikasına uymuyorsa hata mesajı döndürür, uyuyorsa None."""
    if not pw or len(pw) < MIN_SIFRE_UZUNLUK:
        return f"Şifre en az {MIN_SIFRE_UZUNLUK} karakter olmalı."
    if pw == VARSAYILAN_ADMIN_SIFRE:
        return "Varsayılan şifre kullanılamaz."
    if pw.isdigit() or pw.isalpha():
        return "Şifre hem harf hem rakam içermeli."
    return None


def _evet(v) -> bool:
    return str(v or "").strip().lower() in ("evet", "true", "1", "yes")


def sifre_degisimi_gerekli(u: dict | None = None) -> bool:
    u = u if u is not None else current_user()
    return bool(u) and _evet(u.get("Sifre_Degistir"))


def ensure_default_admin():
    """Hiç kullanıcı yoksa varsayılan admin oluştur."""
    df = load_data("kullanici")
    if df.empty:
        row = {
            "Kullanici_Adi": "admin",
            "Sifre_Hash": hash_password(VARSAYILAN_ADMIN_SIFRE),
            "Ad_Soyad": "Sistem Yöneticisi",
            "Rol": "Admin",
            "Daire_ID": "",
            "Telefon": "",
            "Email": "",
            "Aktif": "Evet",
            "Olusturma": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "Sifre_Degistir": "Evet",
        }
        append_row("kullanici", row)


def login(username: str, password: str) -> dict | None:
    df = load_data("kullanici")
    if df.empty:
        return None
    df["Kullanici_Adi"] = df["Kullanici_Adi"].astype(str)
    match = df[df["Kullanici_Adi"].str.lower() == username.lower().strip()]
    if match.empty:
        return None
    u = match.iloc[0].to_dict()
    if str(u.get("Aktif", "")).lower() not in ("evet", "true", "1", "yes"):
        return None
    h = str(u.get("Sifre_Hash", ""))
    if not verify_password(password, h):
        return None
    degistir = _evet(u.get("Sifre_Degistir")) or password == VARSAYILAN_ADMIN_SIFRE
    if is_legacy_hash(h) or (degistir and not _evet(u.get("Sifre_Degistir"))):
        # Eski SHA-256 hash'i bcrypt'e yükselt; varsayılan şifreyle girene değişim zorunlu kıl.
        fields = {"Sifre_Hash": hash_password(password)}
        if degistir:
            fields["Sifre_Degistir"] = "Evet"
        update_user(u["Kullanici_Adi"], **fields)
        u.update(fields)
    return u


def current_user() -> dict | None:
    return st.session_state.get("current_user")


def current_role() -> str | None:
    u = current_user()
    return u.get("Rol") if u else None


def is_logged_in() -> bool:
    return current_user() is not None


def has_access(modul_key: str) -> bool:
    """3 katlı RBAC: Admin bypass → kullanıcı override → DB rol tablosu → sabit fallback."""
    rol = current_role()
    if not rol:
        return False
    if rol == "Admin":
        return True

    u = current_user() or {}

    # Katman 1: Kullanıcı bazlı engel
    try:
        kapali = json.loads(str(u.get("Kapali_Modul", "") or "[]"))
        if modul_key in kapali:
            return False
    except Exception:
        pass

    # Katman 2: Kullanıcı bazlı ek izin
    try:
        ekstra = json.loads(str(u.get("Ekstra_Modul", "") or "[]"))
        if modul_key in ekstra:
            return True
    except Exception:
        pass

    # Katman 3: Dinamik rol tablosu (Google Sheets / CSV)
    try:
        df_yr = load_data("yetki_rol")
        if not df_yr.empty:
            row = df_yr[df_yr["Rol"].astype(str) == str(rol)]
            if not row.empty:
                modul_list = json.loads(str(row.iloc[0].get("Modul_JSON", "[]") or "[]"))
                if modul_list == ["*"]:
                    return True
                return modul_key in modul_list
    except Exception:
        pass

    # Katman 4: Sabit fallback
    yetki = YETKI.get(rol, [])
    if yetki == "*":
        return True
    return modul_key in yetki


def logout():
    for k in ("current_user", "menu_radio"):
        if k in st.session_state:
            del st.session_state[k]


def add_user(kullanici_adi: str, sifre: str, ad_soyad: str, rol: str,
             daire_id: str = "", telefon: str = "", email: str = "") -> tuple[bool, str]:
    hata = sifre_kontrol(sifre)
    if hata:
        return False, hata
    df = load_data("kullanici")
    if not df.empty:
        df["Kullanici_Adi"] = df["Kullanici_Adi"].astype(str)
        if (df["Kullanici_Adi"].str.lower() == kullanici_adi.lower().strip()).any():
            return False, "Bu kullanıcı adı zaten kayıtlı."
    row = {
        "Kullanici_Adi": kullanici_adi.strip(),
        "Sifre_Hash": hash_password(sifre),
        "Ad_Soyad": ad_soyad.strip(),
        "Rol": rol,
        "Daire_ID": daire_id,
        "Telefon": telefon,
        "Email": email,
        "Aktif": "Evet",
        "Olusturma": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "Sifre_Degistir": "Evet",  # admin'in belirlediği geçici şifre ilk girişte değiştirilir
    }
    append_row("kullanici", row)
    return True, "Kullanıcı eklendi."


def update_user(kullanici_adi: str, **fields):
    df = load_data("kullanici")
    if df.empty:
        return
    df["Kullanici_Adi"] = df["Kullanici_Adi"].astype(str)
    mask = df["Kullanici_Adi"].str.lower() == kullanici_adi.lower().strip()
    if not mask.any():
        return
    for k, v in fields.items():
        if k == "sifre" and v:
            # Admin tarafından sıfırlanan şifre geçicidir: ilk girişte değiştirilmeli.
            df.loc[mask, "Sifre_Hash"] = hash_password(v)
            if "Sifre_Degistir" not in df.columns:
                df["Sifre_Degistir"] = ""
            df.loc[mask, "Sifre_Degistir"] = "Evet"
        else:
            if k not in df.columns:
                df[k] = ""
            df.loc[mask, k] = v
    save_data(df, "kullanici")


def change_own_password(eski: str, yeni: str) -> tuple[bool, str]:
    """Giriş yapmış kullanıcının kendi şifresini değiştirmesi."""
    u = current_user()
    if not u:
        return False, "Oturum bulunamadı."
    df = load_data("kullanici")
    df["Kullanici_Adi"] = df["Kullanici_Adi"].astype(str)
    row = df[df["Kullanici_Adi"].str.lower() == str(u["Kullanici_Adi"]).lower()]
    if row.empty or not verify_password(eski, str(row.iloc[0].get("Sifre_Hash", ""))):
        return False, "Mevcut şifre hatalı."
    if eski == yeni:
        return False, "Yeni şifre eskisiyle aynı olamaz."
    hata = sifre_kontrol(yeni)
    if hata:
        return False, hata
    yeni_hash = hash_password(yeni)
    update_user(u["Kullanici_Adi"], Sifre_Hash=yeni_hash, Sifre_Degistir="Hayır")
    u["Sifre_Hash"] = yeni_hash
    u["Sifre_Degistir"] = "Hayır"
    st.session_state["current_user"] = u
    return True, "Şifreniz güncellendi."


def delete_user(kullanici_adi: str):
    df = load_data("kullanici")
    if df.empty:
        return
    df["Kullanici_Adi"] = df["Kullanici_Adi"].astype(str)
    df = df[df["Kullanici_Adi"].str.lower() != kullanici_adi.lower().strip()]
    save_data(df, "kullanici")
