"""Google Sheets veri katmanı (CSV yedekli).

Performans ve eşzamanlılık:
- Okumalar süreç genelinde kısa süreli önbelleğe alınır (CACHE_TTL saniye);
  her yazma ilgili tablonun önbelleğini anında temizler.
- Worksheet nesneleri oturum başına saklanır (her okumada open_by_key yapılmaz).
- save_data artık tüm sayfayı silip yeniden yazmaz. Çağıranın en son okuduğu
  veriyle (snapshot) karşılaştırıp yalnızca farkı uygular:
    yeni satır → append, değişen satır → o satırın güncellenmesi,
    silinen satır → o satırın silinmesi.
  Böylece iki kullanıcı aynı anda farklı kayıt eklediğinde biri diğerini silmez.
  Fark çıkarılamayan durumlarda (ID sütunu yok/tekil değil, şema değişti)
  güvenli tam yazmaya düşer.
"""
from __future__ import annotations
import os
import threading
import time
import pandas as pd
import streamlit as st
from constants import GOOGLE_SCOPES, SHEETS, COLS

try:
    import gspread
    from google.oauth2.service_account import Credentials
    GSPREAD_OK = True
except ImportError:
    GSPREAD_OK = False

FILES = {k: f"vt_{k}.csv" for k in COLS}

CACHE_TTL = 30  # saniye — Sheets'te elle yapılan değişiklikler en geç bu sürede görünür

# Satırı tekil tanımlayan sütun. Varsayılan: tablonun ilk sütunu.
# None → tekil anahtar yok; yalnızca "sona ekleme" farkı uygulanabilir.
ID_COLS = {k: cols[0] for k, cols in COLS.items()}
ID_COLS.update({"checklist": None, "vardiya": None})

def rowcol_to_a1(row: int, col: int) -> str:
    """(3, 28) → 'AB3'"""
    letters = ""
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row}"


_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()


# ── Bağlantı ────────────────────────────────────────────────────────────────

def _build_client(creds_dict: dict):
    creds = Credentials.from_service_account_info(creds_dict, scopes=GOOGLE_SCOPES)
    # gspread 6.x kaldırdı gspread.authorize() → gspread.Client kullan
    if hasattr(gspread, "authorize"):
        return gspread.authorize(creds)          # gspread < 6
    return gspread.Client(auth=creds)            # gspread >= 6


def _secrets_has(key: str) -> bool:
    try:
        return key in st.secrets
    except Exception:  # secrets.toml hiç yoksa Streamlit hata fırlatır
        return False


def get_gs_client():
    if not GSPREAD_OK:
        return None
    if "gs_client_obj" in st.session_state:
        return st.session_state["gs_client_obj"]

    creds_dict = st.session_state.get("gs_creds")
    if creds_dict is None:
        if _secrets_has("gcp_service_account"):
            creds_dict = dict(st.secrets["gcp_service_account"])
            st.session_state["gs_creds"] = creds_dict
        else:
            return None
    try:
        client = _build_client(creds_dict)
        st.session_state["gs_client_obj"] = client
        return client
    except Exception as e:
        st.error(f"Google bağlantı hatası: {e}")
        return None


def _sid() -> str:
    sid = st.session_state.get("gs_sid", "").strip()
    if not sid and _secrets_has("spreadsheet_id"):
        sid = st.secrets["spreadsheet_id"]
        st.session_state["gs_sid"] = sid
    return sid


def get_worksheet(key: str):
    client = get_gs_client()
    sid = _sid()
    if client is None or not sid:
        return None
    ws_cache = st.session_state.setdefault("_ws_cache", {})
    ck = (sid, key)
    if ck in ws_cache:
        return ws_cache[ck]
    try:
        sh = st.session_state.get("_sh_obj")
        if sh is None or getattr(sh, "id", None) != sid:
            sh = client.open_by_key(sid)
            st.session_state["_sh_obj"] = sh
        try:
            ws = sh.worksheet(SHEETS[key])
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(title=SHEETS[key], rows=2000, cols=len(COLS[key]))
            ws.append_row(COLS[key])
        ws_cache[ck] = ws
        return ws
    except Exception as e:
        st.error(f"Google Sheets erişim hatası: {e}")
        return None


def gs_connected() -> bool:
    return bool(get_gs_client() and _sid())


# ── Önbellek ve snapshot ────────────────────────────────────────────────────

def invalidate(key: str | None = None):
    """Önbelleği temizle (key=None → tüm tablolar)."""
    with _cache_lock:
        if key is None:
            _cache.clear()
        else:
            for ck in [ck for ck in _cache if ck[1] == key]:
                _cache.pop(ck, None)


def _remember(key: str, df: pd.DataFrame):
    st.session_state.setdefault("_db_snap", {})[key] = df.copy(deep=True)


def _shape(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    for c in cols:
        if c not in df.columns:
            df[c] = ""
    return df[cols] if not df.empty else df


# ── Okuma ───────────────────────────────────────────────────────────────────

def load_data(key: str) -> pd.DataFrame:
    cols = COLS[key]
    ws = get_worksheet(key)
    if ws:
        ck = (_sid(), key)
        now = time.time()
        with _cache_lock:
            hit = _cache.get(ck)
        records = hit[1] if hit and now - hit[0] < CACHE_TTL else None
        try:
            if records is None:
                records = ws.get_all_records()
                with _cache_lock:
                    _cache[ck] = (now, records)
            df = pd.DataFrame(records) if records else pd.DataFrame(columns=cols)
            df = _shape(df, cols)
            _remember(key, df)
            return df
        except Exception as e:
            st.warning(f"Google Sheets okuma hatası ({key}): {e}")
    if os.path.exists(FILES[key]):
        try:
            df = _shape(pd.read_csv(FILES[key]), cols)
            _remember(key, df)
            return df
        except Exception:
            pass
    df = pd.DataFrame(columns=cols)
    _remember(key, df)
    return df


# ── Yazma ───────────────────────────────────────────────────────────────────

def _norm(df: pd.DataFrame) -> pd.DataFrame:
    return df.reset_index(drop=True).fillna("").astype(str)


def _row_values(row: pd.Series, header: list[str]) -> list[str]:
    return ["" if pd.isna(row.get(h, "")) else str(row.get(h, "")) for h in header]


def _ensure_grid(ws, n_rows: int, n_cols: int):
    if ws.col_count < n_cols:
        ws.add_cols(n_cols - ws.col_count)
    if ws.row_count < n_rows:
        ws.add_rows(n_rows - ws.row_count)


def _full_write(ws, df: pd.DataFrame):
    """Önce yaz, sonra artan eski satırları temizle (clear→update sırasının
    aksine, yazma başarısız olursa veri kaybolmaz)."""
    rows = [df.columns.tolist()] + df.fillna("").astype(str).values.tolist()
    n_old = len(ws.col_values(1))
    _ensure_grid(ws, max(len(rows), n_old), len(rows[0]))
    ws.update(values=rows, range_name="A1")
    if n_old > len(rows):
        last = rowcol_to_a1(n_old, max(len(rows[0]), ws.col_count))
        ws.batch_clear([f"A{len(rows) + 1}:{last}"])


def _smart_save(ws, df: pd.DataFrame, key: str) -> bool:
    """Snapshot'a göre farkı uygula. Uygulanamıyorsa False döner (→ tam yazma)."""
    snap = st.session_state.get("_db_snap", {}).get(key)
    if snap is None:
        return False
    local, base = _norm(df), _norm(snap)
    header = ws.row_values(1)
    if not header or set(header) != set(local.columns):
        return False  # şema değişmiş (yeni sütun vb.)

    idc = ID_COLS.get(key)
    usable_id = (
        idc and idc in local.columns and idc in base.columns
        and local[idc].is_unique and base[idc].is_unique
        and (local[idc] != "").all()
    )

    if not usable_id:
        # Yalnızca "mevcut satırlar aynı, sona yeni satır eklendi" durumu güvenli.
        n = len(base)
        if len(local) < n or not local.iloc[:n][base.columns.tolist()].equals(base):
            return False
        new_rows = local.iloc[n:]
        if not new_rows.empty:
            ws.append_rows([_row_values(r, header) for _, r in new_rows.iterrows()])
        return True

    base_ids = set(base[idc])
    local_ids = set(local[idc])
    added = local[~local[idc].isin(base_ids)]
    deleted = base_ids - local_ids
    base_by_id = base.set_index(idc)
    common_cols = [c for c in local.columns if c in base.columns and c != idc]
    changed = [
        r for _, r in local[local[idc].isin(base_ids)].iterrows()
        if any(r[c] != base_by_id.at[r[idc], c] for c in common_cols)
    ]
    if not (len(added) or deleted or changed):
        return True

    # Güncel satır numaralarını sunucudan al (başkalarının ekleme/silmeleri dahil)
    remote_ids = ws.col_values(header.index(idc) + 1)[1:]
    pos = {}
    for i, v in enumerate(remote_ids):
        pos.setdefault(str(v), i + 2)  # 1. satır başlık

    if changed:
        last_col = len(header)
        data = []
        for r in changed:
            rn = pos.get(r[idc])
            if rn is None:
                continue  # bu arada başka biri silmiş
            data.append({"range": f"A{rn}:{rowcol_to_a1(rn, last_col)}",
                         "values": [_row_values(r, header)]})
        if data:
            ws.batch_update(data)
    for rn in sorted((pos[i] for i in deleted if i in pos), reverse=True):
        ws.delete_rows(rn)
    if len(added):
        ws.append_rows([_row_values(r, header) for _, r in added.iterrows()])
    return True


def save_data(df: pd.DataFrame, key: str):
    ws = get_worksheet(key)
    if ws:
        try:
            if not _smart_save(ws, df, key):
                _full_write(ws, df)
            invalidate(key)
            _remember(key, df)  # aynı çalıştırmada ikinci kayıt da fark üzerinden gitsin
            return
        except Exception as e:
            invalidate(key)
            st.session_state.get("_db_snap", {}).pop(key, None)
            st.warning(f"Google Sheets yazma hatası ({key}): {e}")
    df.to_csv(FILES[key], index=False)
    _remember(key, df)


def append_row(key: str, row: dict):
    """Tek satır ekle — Sheets'te doğrudan append, tabloyu yeniden yazmaz."""
    ws = get_worksheet(key)
    if ws:
        try:
            header = ws.row_values(1) or COLS[key]
            missing = [c for c in row if c not in header]
            if not missing:
                ws.append_row(_row_values(pd.Series(row), header))
                invalidate(key)
                return load_data(key)
        except Exception as e:
            st.warning(f"Google Sheets ekleme hatası ({key}): {e}")
            invalidate(key)
    df = load_data(key)
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    save_data(df, key)
    return df
