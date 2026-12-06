import streamlit as st
import pandas as pd
import yfinance as yf
import io
import time
import math

st.set_page_config(page_title='Stock Momentum 2.1',page_icon='📈')
st.title('Stock Momentum 2.1')
st.caption('US • UK • zone euro | Yahoo Finance, données potentiellement différées')
REGIONS={'US':['us'],'UK':['gb'],'EUR':['at','be','hr','cy','ee','fi','fr','de','gr','ie','it','lv','lt','lu','mt','nl','pt','sk','si','es','bg']}
@st.cache_data(ttl=21600)
def fx_rate(c):
    if c=='EUR': return 1.
    if c in ('GBp','GBX'): return fx_rate('GBP')/100
    try: return float(yf.Ticker(c+'EUR=X').history(period='5d').Close.dropna().iloc[-1])
    except Exception: return None

@st.cache_data(ttl=21600)
def discover(region, mincap):
    # Yahoo screener supports region and intradaymarketcap (USD-normalized
    # screening is not assumed here: exact EUR filtering is done later).
    rows=[]; offset=0; total=None; issue=''
    try:
        try:
            q=yf.EquityQuery('eq',['region',region])
        except ValueError:
            if region != 'gb': raise
            q=yf.EquityQuery('eq',['region','uk'])
    except ValueError as e:
        return [], None, f'Région non reconnue par Yahoo Finance ({region}): {e}'
    except Exception as e:
        return [], None, f'Erreur de construction de la requête: {e}'
    while True:
        try:
            r=yf.screen(q,offset=offset,size=250,sortField='ticker',sortAsc=True)
            batch=r.get('quotes',[]); total=r.get('total',total)
            rows.extend(batch); offset+=len(batch)
            if not batch or (total is not None and offset>=total): break
            if offset>=10000: issue='Limite de pagination Yahoo atteinte'; break
            time.sleep(.15)
        except Exception as e:
            issue=str(e); break
    return rows,total,issue

@st.cache_data(ttl=3600)
def prices(tickers,months):
    end=pd.Timestamp.today().normalize(); start=end-pd.DateOffset(months=months)
    d=yf.download(list(tickers),start=(start-pd.Timedelta(days=10)).date(),end=(end+pd.Timedelta(days=1)).date(),auto_adjust=True,progress=False,threads=4)
    if d.empty: return []
    p=d['Close']; v=d['Volume']
    if isinstance(p,pd.Series): p=p.to_frame(name=tickers[0]); v=v.to_frame(name=tickers[0])
    rows=[]
    for t in tickers:
        if t not in p: continue
        s=p[t].dropna(); a=s[s.index<=start]; b=s[s.index<=end]
        if a.empty or b.empty or (start-a.index[-1]).days>7 or (end-b.index[-1]).days>7 or a.iloc[-1]<=0: continue
        rows.append(dict(ticker=t,return_pct=100*(b.iloc[-1]/a.iloc[-1]-1),turnover_local=(p[t]*v[t]).dropna().tail(20).mean(),price_date=str(b.index[-1].date())))
    return rows

@st.cache_data(ttl=86400)
def metadata(t):
    try:
        i=yf.Ticker(t).info
        return {k:i.get(k) for k in ['sector','industry','marketCap','currency','quoteType','targetMeanPrice','recommendationKey','currentPrice']}
    except Exception: return {}

markets=st.multiselect('Marchés',list(REGIONS),default=list(REGIONS))
months=st.selectbox('Période (mois)',[1,3,6,12],index=2)
threshold=st.number_input('Hausse strictement supérieure à (%)',value=30.)
cap=st.number_input('Capitalisation minimale (millions EUR)',value=300.,min_value=0.)
liquidity=st.number_input('Liquidité quotidienne minimale (EUR)',value=500000.,min_value=0.)
limit=st.number_input('Limite de titres par pays (0 = aucune limite volontaire)',min_value=0,value=0,step=100)
st.caption('Première analyse potentiellement longue. Les pays non couverts, données manquantes et limites de pagination sont signalés. Les places sont celles classées par région chez Yahoo.')
if st.button('Lancer le screening',type='primary'):
    st.session_state.pop('results',None)
    records=[]; coverage=[]; errors=[]
    regions=[(m,r) for m in markets for r in REGIONS[m]]
    if not regions: st.stop()
    bar=st.progress(0,text='Découverte des marchés')
    for j,(m,r) in enumerate(regions):
        try:
            quotes,total,issue=discover(r,cap)
        except Exception as e:
            quotes,total,issue=[],None,str(e)
        unique={q.get('symbol'):q for q in quotes if q.get('symbol') and q.get('quoteType')=='EQUITY'}
        coverage.append(dict(market=m,country=r,yahoo_total=total,received=len(quotes),equities=len(unique),issue=issue or ('Aucun titre retourné' if not quotes else '')))
        for t,q in list(unique.items())[:int(limit) or None]:
            records.append(dict(ticker=t,market=m,country=r,name=q.get('longName') or q.get('shortName') or t,currency=q.get('currency'),marketCap=q.get('marketCap'),sector=q.get('sector'),industry=q.get('industry')))
        bar.progress((j+1)/len(regions))
    if not records:
        st.dataframe(pd.DataFrame(coverage)); st.error('Aucun univers disponible. Yahoo peut bloquer les requêtes.'); st.stop()
    u=pd.DataFrame(records).drop_duplicates('ticker').reset_index(drop=True)
    # Enrich missing sector/cap/currency; do not silently discard unknowns.
    bar=st.progress(0,text='Classification et capitalisation')
    for j,row in u.iterrows():
        if any(pd.isna(row[k]) or row[k]=='' for k in ['sector','marketCap','currency']):
            m=metadata(row.ticker)
            for k in ['sector','industry','marketCap','currency']:
                if (pd.isna(row[k]) or row[k]=='') and m.get(k) is not None: u.at[j,k]=m[k]
        bar.progress((j+1)/len(u))
    def cap_eur(row):
        c=row.currency
        if pd.isna(c) or pd.isna(row.marketCap): return None
        rate=fx_rate('GBP' if c in ('GBp','GBX') else c)
        return float(row.marketCap)*rate if rate else None
    u['cap_eur']=pd.to_numeric(u.apply(cap_eur,axis=1),errors='coerce')
    eligible=u[u.cap_eur.notna() & (u.cap_eur>=cap*1e6)].copy()
    parts=[]; bar=st.progress(0,text='Cours historiques')
    for n in range(0,len(eligible),75):
        try: parts.extend(prices(tuple(eligible.ticker.iloc[n:n+75]),months))
        except Exception as e: errors.append(str(e))
        bar.progress(min(1,(n+75)/len(eligible)))
    p=pd.DataFrame(parts,columns=['ticker','return_pct','turnover_local','price_date'])
    a=eligible.merge(p,on='ticker',how='left')
    def turnover(row):
        if pd.isna(row.currency) or pd.isna(row.turnover_local): return None
        rate=fx_rate(row.currency); return row.turnover_local*rate if rate else None
    a['turnover_eur']=pd.to_numeric(a.apply(turnover,axis=1),errors='coerce') if not a.empty else pd.Series(dtype=float)
    valid=a[a.return_pct.notna() & a.turnover_eur.notna() & (a.turnover_eur>=liquidity)].copy()
    valid['sector']=valid.sector.fillna('Inconnu').replace('','Inconnu')
    valid['winner']=valid.return_pct>threshold
    summary=valid.groupby('sector').winner.agg(['size','sum']).rename(columns={'size':'analysés','sum':'gagnants'}); summary['% gagnants']=100*summary.gagnants/summary.analysés
    winners=valid[valid.winner].sort_values('return_pct',ascending=False).copy()
    st.session_state['results']=(u,a,valid,winners,summary,pd.DataFrame(coverage),errors,months,threshold)
if 'results' in st.session_state:
    u,a,valid,winners,summary,cov,errors,months,threshold=st.session_state['results']
    st.metric('Actions découvertes (tickers uniques)',len(u)); st.metric('Actions analysables et éligibles',len(valid)); st.metric('Gagnants',len(winners))
    st.caption(f'Capitalisation inconnue : {u.cap_eur.isna().sum()} | Cours manquants parmi les capitalisations éligibles : {a.return_pct.isna().sum()} | Lots en erreur : {len(errors)}')
    with st.expander('Couverture par pays et erreurs',expanded=True): st.dataframe(cov,hide_index=True); st.write(errors)
    st.subheader('Momentum sectoriel'); st.dataframe(summary.sort_values('% gagnants',ascending=False)); st.caption('Dénominateur : titres éligibles avec données calculables, pas toutes les actions cotées. Plusieurs cotations d’une même entreprise peuvent subsister.')
    if not summary.empty: st.bar_chart(summary['% gagnants'])
    st.subheader('Actions gagnantes'); st.dataframe(winners,hide_index=True)
    st.text_area('Requête presse et analystes à copier dans ChatGPT',f'Analyse les perspectives des secteurs suivants issus d’un screening Yahoo sur {months} mois, seuil > {threshold}%. Résultats (effectifs et proportions): {summary.to_string()}. Recherche presse et analystes récents, cite les sources, évalue valorisations, risques et propose une allocation 60% EUR / 40% USD. Tiens compte de la couverture partielle et des petits effectifs.')
    buf=io.BytesIO()
    with pd.ExcelWriter(buf,engine='openpyxl') as w:
        for name,d in [('Univers',u),('Cours',a),('Eligibles',valid),('Gagnants',winners),('Secteurs',summary.reset_index()),('Couverture',cov)]: d.to_excel(w,sheet_name=name,index=False)
    st.download_button('Exporter Excel',buf.getvalue(),'momentum_v2.xlsx')
