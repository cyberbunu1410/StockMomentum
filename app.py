import streamlit as st
import pandas as pd
import yfinance as yf
import datetime as dt
import io
st.set_page_config(page_title='Stock Momentum',page_icon='📈')
st.title('Stock Momentum & Sector Intelligence')
st.caption('Screening en devise locale • données Yahoo Finance non garanties')
@st.cache_data(ttl=86400)
def universe():
    frames=[]
    for url,market in [('https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt','US'),('https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt','US')]:
        d=pd.read_csv(url,sep='|'); c='Symbol' if 'Symbol' in d else 'ACT Symbol'; d=d[(d['ETF']=='N') & (d['Test Issue']=='N')]; frames.append(pd.DataFrame({'ticker':d[c].str.replace('.','-',regex=False),'market':market,'sector':'','name':d['Security Name']}))
    return pd.concat(frames,ignore_index=True).drop_duplicates('ticker')
@st.cache_data(ttl=3600)
def prices(tickers,months):
    end=pd.Timestamp.today().normalize(); start=end-pd.DateOffset(months=months)
    d=yf.download(list(tickers),start=(start-pd.Timedelta(days=10)).date(),end=(end+pd.Timedelta(days=1)).date(),auto_adjust=False,progress=False,threads=4)
    p=d['Close']; v=d['Volume']; p=p.to_frame() if isinstance(p,pd.Series) else p; v=v.to_frame() if isinstance(v,pd.Series) else v
    # Adjust for splits using Yahoo's historical close convention; dividends excluded.
    rows=[]
    for t in tickers:
        if t not in p: continue
        s=p[t].dropna(); a=s[s.index<=start]; b=s[s.index<=end]
        if a.empty or b.empty or (start-a.index[-1]).days>7 or (end-b.index[-1]).days>7: continue
        rows.append({'ticker':t,'return_pct':100*(b.iloc[-1]/a.iloc[-1]-1),'turnover_local':(p[t]*v[t]).tail(20).mean()})
    return pd.DataFrame(rows,columns=['ticker','return_pct','turnover_local'])
@st.cache_data(ttl=86400)
def metadata(t):
    try:
        i=yf.Ticker(t).info; return {k:i.get(k) for k in ['sector','industry','marketCap','currency','financialCurrency','quoteType','targetMeanPrice','recommendationKey','currentPrice']}
    except Exception: return {}
markets=st.multiselect('Marchés',['US','UK','EUR'],default=['US','UK','EUR'])
months=st.selectbox('Période (mois)',[1,3,6,12],index=2)
threshold=st.number_input('Hausse minimale (%)',value=30.)
cap=st.number_input('Capitalisation minimale (millions EUR)',value=300.,min_value=0.)
liquidity=st.number_input('Liquidité quotidienne minimale (EUR)',value=500000.,min_value=0.)
file=st.file_uploader('Univers complémentaire CSV (ticker,market,sector facultatif,name facultatif)',type='csv')
st.caption('US : listes Nasdaq Trader. UK/EUR : importer une liste de tickers Yahoo ; aucune couverture exhaustive automatique de ces marchés dans cette version.')
limit=st.number_input('Nombre maximal de titres (0 = tous)',min_value=0,value=0,step=100)
if st.button('Lancer le screening',type='primary'):
    try:
        u=universe() if 'US' in markets else pd.DataFrame(columns=['ticker','market','sector','name'])
        if file:
            extra=pd.read_csv(file).fillna(''); assert {'ticker','market'}<=set(extra.columns),'Colonnes ticker et market obligatoires'; u=pd.concat([u,extra],ignore_index=True)
        u=u[u.market.isin(markets)].drop_duplicates('ticker').reset_index(drop=True)
        if limit: u=u.head(int(limit))
        if u.empty: st.error('Aucun titre dans les marchés sélectionnés.'); st.stop()
        missing=set(markets)-set(u.market); 
        if missing: st.warning('Marchés non couverts : '+', '.join(sorted(missing)))
        progress=st.progress(0); parts=[]; errors=[]
        for n in range(0,len(u),100):
            try: parts.append(prices(tuple(u.ticker.iloc[n:n+100]),months))
            except Exception as e: errors.append(str(e))
            progress.progress(min(1,(n+100)/len(u)))
        if not parts: st.error('Aucune donnée reçue.'); st.stop()
        allp=u.merge(pd.concat(parts),on='ticker',how='left'); winners=allp[allp.return_pct>threshold].copy()
        # Metadata only for winners: no claim of sector-wide breadth.
        fx={ 'EUR':1.0 }
        for c in ['USD','GBP']:
            try: fx[c]=float(yf.Ticker(c+'EUR=X').history(period='5d').Close.dropna().iloc[-1])
            except Exception: pass
        records=[]; bar=st.progress(0,text='Enrichissement des gagnants')
        for j,(_,r) in enumerate(winners.iterrows()):
            m=metadata(r.ticker); out=r.to_dict(); out.update({k:v for k,v in m.items() if v is not None}); c=m.get('currency'); rate=fx.get('GBP' if c in ['GBp','GBX'] else c); price_rate=rate/100 if rate and c in ['GBp','GBX'] else rate
            out['cap_eur']=m.get('marketCap',0)*rate if rate and m.get('marketCap') else None
            out['turnover_eur']=r.turnover_local*price_rate if price_rate else None
            out['status']='incomplet' if out['cap_eur'] is None or out['turnover_eur'] is None or m.get('quoteType') is None else ('retenu' if out['cap_eur']>=cap*1e6 and out['turnover_eur']>=liquidity and m.get('quoteType')=='EQUITY' else 'exclu')
            records.append(out); bar.progress((j+1)/len(winners))
        result=pd.DataFrame(records); st.session_state['results']=(allp,result,errors,months,threshold)
    except Exception as e: st.error(str(e))
if 'results' in st.session_state:
    allp,result,errors,months,threshold=st.session_state['results']; st.metric('Titres avec performance calculable',f'{allp.return_pct.notna().sum()} / {len(allp)}'); st.metric('Gagnants bruts',len(result));
    if errors: st.warning(f'{len(errors)} lots en erreur')
    if not result.empty:
        selected=result[result.status=='retenu']; st.metric('Gagnants retenus',len(selected)); st.metric('Métadonnées incomplètes',int((result.status=='incomplet').sum())); st.dataframe(result.sort_values('return_pct',ascending=False),hide_index=True)
        if 'sector' in selected and not selected.empty:
            counts=selected.sector.fillna('Inconnu').replace('','Inconnu').value_counts(); st.subheader('Nombre de gagnants par secteur'); st.bar_chart(counts); st.caption('Nombre absolu, pas proportion de toutes les sociétés du secteur.'); st.text_area('Requête à copier dans ChatGPT',f'Analyse les perspectives 2027–2028 de ces secteurs issus du screening sur {months} mois (> {threshold}%): {counts.to_dict()}. Recherche presse et analystes récents, cite les sources, examine valorisations et risques, propose une allocation EUR/USD. Les comptes ne sont pas des taux de réussite sectoriels.')
    buf=io.BytesIO()
    with pd.ExcelWriter(buf,engine='openpyxl') as w:
        allp.to_excel(w,sheet_name='Univers',index=False); result.to_excel(w,sheet_name='Gagnants',index=False)
    st.download_button('Exporter Excel',buf.getvalue(),'momentum.xlsx')
