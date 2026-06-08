from __future__ import annotations
from datetime import date
import pandas as pd
import streamlit as st
from db import load_data, save_data
from constants import EKIPMAN_KATEGORI
from barkod import yeni_barkod_id, make_qr, make_barcode, toplu_barkod_pdf
from style import section_header, data_table, kpi_card, asset_card, card

def render(secilen_tarih: date):
    section_header('Ekipman & Barkod', 'Varlık envanteri, QR ve bakım takibi', pill='ENVANTER')
    df = load_data('ekipman')
    mode = st.radio('Görünüm', ['📦 Ekipmanlar','➕ Yeni Ekipman','🏷️ Barkod / QR'], horizontal=True, label_visibility='collapsed')
    st.divider()
    if mode.startswith('📦'): _list(df)
    elif mode.startswith('➕'): _new(df)
    else: _labels(df)

def _list(df):
    c1,c2,c3,c4 = st.columns(4)
    with c1: kpi_card('Toplam Ekipman', len(df), '📦')
    with c2: kpi_card('Aktif', int((df.get('Durum',pd.Series(dtype=str))=='Aktif').sum()) if not df.empty else 0, '✅')
    with c3: kpi_card('Bakımda', int((df.get('Durum',pd.Series(dtype=str))=='Bakımda').sum()) if not df.empty else 0, '🛠️')
    with c4: kpi_card('Arızalı', int((df.get('Durum',pd.Series(dtype=str))=='Arızalı').sum()) if not df.empty else 0, '⚠️')
    st.write('')
    f1,f2,f3 = st.columns([1.2,1.2,2])
    kategori = f1.multiselect('Kategori', EKIPMAN_KATEGORI)
    durum = f2.multiselect('Durum', ['Aktif','Bakımda','Arızalı','Pasif','Hurda'])
    q = f3.text_input('Ara', placeholder='🔍 ekipman, lokasyon, barkod...')
    g = df.copy()
    if kategori and 'Kategori' in g.columns: g = g[g['Kategori'].isin(kategori)]
    if durum and 'Durum' in g.columns: g = g[g['Durum'].isin(durum)]
    if q and not g.empty:
        hay = g.astype(str).agg(' '.join, axis=1).str.lower(); g = g[hay.str.contains(q.lower(), na=False)]
    view = st.toggle('Kart görünümü', value=True)
    if view:
        cols = st.columns(3)
        for i, (_, r) in enumerate(g.head(12).iterrows()):
            with cols[i % 3]:
                asset_card(r.get('Ekipman_Adi','-'), f"{r.get('Kategori','-')} · {r.get('Lokasyon','-')}", r.get('Durum','Aktif'), 'Barkod', r.get('Barkod_ID','-'), 'Sonraki Bakım', r.get('Sonraki_Bakim','-'))
        if g.empty: st.markdown('<div class="empty">Ekipman kaydı bulunamadı.</div>', unsafe_allow_html=True)
    else:
        data_table(g, [('Barkod_ID','Barkod'),('Ekipman_Adi','Ekipman'),('Kategori','Kategori'),('Lokasyon','Lokasyon'),('Marka_Model','Marka/Model'),('Seri_No','Seri No'),('Sonraki_Bakim','Sonraki Bakım'),('Durum','Durum')], status_cols=['Durum'], id_cols=['Barkod_ID'])
    st.write('')
    with st.expander('Seçili ekipmanı düzenle / sil', expanded=False):
        ids = g['Barkod_ID'].astype(str).tolist() if 'Barkod_ID' in g.columns else []
        sec = st.selectbox('Ekipman seç', ids, key='ekp_sec',
                           format_func=lambda x: f"{g[g['Barkod_ID'].astype(str)==x]['Ekipman_Adi'].values[0]} ({x})" if x in g['Barkod_ID'].astype(str).values else x)
        if sec:
            _edit(sec, df)

def _new(df):
    st.markdown('<div class="form-card">', unsafe_allow_html=True)
    card('Yeni Ekipman', 'QR ve Code-128 barkodlu varlık kaydı oluşturun')
    with st.form('add_ekipman_pro'):
        c1,c2,c3 = st.columns(3)
        ad = c1.text_input('Ekipman adı *')
        kat = c2.selectbox('Kategori', EKIPMAN_KATEGORI)
        durum = c3.selectbox('Durum', ['Aktif','Bakımda','Arızalı','Pasif','Hurda'])
        c4,c5,c6 = st.columns(3)
        lok = c4.text_input('Lokasyon')
        marka = c5.text_input('Marka / Model')
        seri = c6.text_input('Seri No')
        c7,c8 = st.columns(2)
        satin = c7.date_input('Satın alma tarihi', value=date.today())
        sonraki = c8.date_input('Sonraki bakım', value=date.today())
        notlar = st.text_area('Notlar')
        if st.form_submit_button('➕ Ekipman Kaydet', type='primary', use_container_width=True):
            if not ad.strip(): st.error('Ekipman adı zorunlu.'); return
            row = {'Barkod_ID':yeni_barkod_id(),'Ekipman_Adi':ad.strip(),'Kategori':kat,'Lokasyon':lok,'Marka_Model':marka,'Seri_No':seri,'Satin_Alma':str(satin),'Sonraki_Bakim':str(sonraki),'Durum':durum,'Notlar':notlar}
            df = pd.concat([df, pd.DataFrame([row])], ignore_index=True); save_data(df,'ekipman')
            st.success(f'Ekipman kaydedildi: {row["Barkod_ID"]}'); st.rerun()
    st.markdown('</div>', unsafe_allow_html=True)

def _edit(sec: str, df: pd.DataFrame):
    row = df[df['Barkod_ID'].astype(str) == sec].iloc[0]
    with st.form(f'edit_ekp_{sec}'):
        c1, c2, c3 = st.columns(3)
        ad = c1.text_input('Ekipman Adı', value=str(row.get('Ekipman_Adi', '')))
        kat = c2.selectbox('Kategori', EKIPMAN_KATEGORI,
                           index=EKIPMAN_KATEGORI.index(row.get('Kategori')) if row.get('Kategori') in EKIPMAN_KATEGORI else 0)
        durumlar = ['Aktif', 'Bakımda', 'Arızalı', 'Pasif', 'Hurda']
        durum = c3.selectbox('Durum', durumlar,
                             index=durumlar.index(row.get('Durum')) if row.get('Durum') in durumlar else 0)
        c4, c5, c6 = st.columns(3)
        lok = c4.text_input('Lokasyon', value=str(row.get('Lokasyon', '')))
        marka = c5.text_input('Marka / Model', value=str(row.get('Marka_Model', '')))
        seri = c6.text_input('Seri No', value=str(row.get('Seri_No', '')))
        c7, c8 = st.columns(2)
        try:
            satin_val = pd.to_datetime(row.get('Satin_Alma')).date()
        except Exception:
            satin_val = date.today()
        try:
            sonraki_val = pd.to_datetime(row.get('Sonraki_Bakim')).date()
        except Exception:
            sonraki_val = date.today()
        satin = c7.date_input('Satın Alma', value=satin_val)
        sonraki = c8.date_input('Sonraki Bakım', value=sonraki_val)
        notlar = st.text_area('Notlar', value=str(row.get('Notlar', '')))
        col_s, col_d = st.columns(2)
        if col_s.form_submit_button('💾 Güncelle', type='primary'):
            mask = df['Barkod_ID'].astype(str) == sec
            df.loc[mask, 'Ekipman_Adi'] = ad
            df.loc[mask, 'Kategori'] = kat
            df.loc[mask, 'Durum'] = durum
            df.loc[mask, 'Lokasyon'] = lok
            df.loc[mask, 'Marka_Model'] = marka
            df.loc[mask, 'Seri_No'] = seri
            df.loc[mask, 'Satin_Alma'] = str(satin)
            df.loc[mask, 'Sonraki_Bakim'] = str(sonraki)
            df.loc[mask, 'Notlar'] = notlar
            save_data(df, 'ekipman')
            st.success('Ekipman güncellendi.')
            st.rerun()
        if col_d.form_submit_button('🗑️ Sil'):
            df2 = df[df['Barkod_ID'].astype(str) != sec]
            save_data(df2, 'ekipman')
            st.warning('Ekipman silindi.')
            st.rerun()


def _labels(df):
    st.markdown('<div class="form-card">', unsafe_allow_html=True)
    card('Barkod / QR Etiketleri', 'Tekil veya toplu etiket üretimi')
    if df.empty:
        st.info('Önce ekipman ekleyin.'); st.markdown('</div>', unsafe_allow_html=True); return
    sec = st.selectbox('Ekipman seç', df['Barkod_ID'].astype(str).tolist())
    row = df[df['Barkod_ID'].astype(str)==sec].iloc[0]
    c1,c2 = st.columns(2)
    qr = make_qr(f"{row.get('Barkod_ID')} | {row.get('Ekipman_Adi')} | {row.get('Lokasyon')}")
    bc = make_barcode(str(row.get('Barkod_ID')))
    if qr: c1.image(qr, caption='QR Kod')
    if bc: c2.image(bc, caption='Code-128 Barkod')
    items = [{'id':r.get('Barkod_ID',''),'ad':r.get('Ekipman_Adi',''),'lokasyon':r.get('Lokasyon','')} for _,r in df.iterrows()]
    pdf = toplu_barkod_pdf(items)
    if pdf: st.download_button('📄 Toplu Barkod PDF İndir', pdf, 'ekipman_barkodlari.pdf', 'application/pdf', use_container_width=True)
    st.markdown('</div>', unsafe_allow_html=True)
