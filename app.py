import io
import time
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title='Stock Momentum V3.2', page_icon='📈', layout='wide')
st.title('Stock Momentum V3.2')
st.caption('TradingView Scanner — données potentiellement différées, accès non officiel')
MARKETS={'US':['america'],'UK':['uk'],'EUR':['austria','belgium','bulgaria','croatia','cyprus','estonia','finland','france','germany','greece','ireland','italy','latvia','lithuania','luxembourg','malta','netherlands','portugal','slovakia','slovenia','spain']}
FIELDS=['name','description','exchange','currency','sector','industry','market_cap_basic','close','average_volume_30d_calc','average_volume_10d_calc','average_volume_90d_calc','Perf.1M','Perf.3M','Perf.6M','Perf.Y']
PERF={1:'Perf.1M',3:'Perf.3M',6:'Perf.6M',12:'Perf.Y'}

@st.cache_data(ttl=3600)
def scan(market):
    rows=[]; total=None; issue=''; offset=0
    while True:
        payload={'filter':[{'left':'type','operation':'equal','right':'stock'},{'left':'subtype','operation':'equal','right':'common'}], 'options':{'lang':'en'},'markets':[market],'symbols':{'query':{'types':[]},'tickers':[]},'columns':FIELDS,'sort':{'sortBy':'name','sortOrder':'asc'},'range':[offset,offset+500]}
        try:
            r=requests.post(f'https://scanner.tradingview.com/{market}/scan',json=payload,timeout=25)
            r.raise_for_status(); data=r.json(); total=data.get('totalCount'); batch=data.get('data',[])
            for item in batch:
                rows.append(dict(zip(FIELDS,item['d']),ticker=item['s']))
            offset+=len(batch)
            if not batch or (total is not None and offset>=total): break
            if len(batch)<500: break
            if offset>=50000: issue='Limite de sécurité de pagination'; break
            time.sleep(.2)
        except Exception as e:
            issue=str(e); break
    if total is not None and offset<total and not issue: issue='Pagination incomplète'
    if not rows and not issue: issue='Aucun titre retourné'
    return rows,total,issue

@st.cache_data(ttl=3600)
def fx():
    r=requests.get('https://api.frankfurter.dev/v1/latest?base=EUR',timeout=15); r.raise_for_status()
    rates={k:1/float(v) for k,v in r.json()['rates'].items()}; rates['EUR']=1.; rates['GBX']=rates['GBP']/100; rates['GBp']=rates['GBP']/100
    return rates

with st.form('filters'):
    groups=st.multiselect('Marchés',list(MARKETS),default=list(MARKETS))
    months=st.selectbox('Période (mois)',list(PERF),index=2)
    threshold=st.number_input('Hausse strictement supérieure (%)',value=30.)
    cap=st.number_input('Capitalisation minimale (millions EUR)',min_value=0.,value=300.)
    liquidity=st.number_input('Liquidité quotidienne estimée minimale (EUR)',min_value=0.,value=500000.)
    submitted=st.form_submit_button('Lancer le screening',type='primary')
if st.button('Vider le cache et actualiser au prochain screening'):
    st.cache_data.clear(); st.session_state.pop('result',None)
if submitted:
    st.session_state.pop('result',None)
    targets=[(g,m) for g in groups for m in MARKETS[g]]
    if not targets: st.warning('Sélectionner un marché'); st.stop()
    records=[]; coverage=[]; bar=st.progress(0)
    for i,(g,m) in enumerate(targets):
        bar.progress(i/len(targets),text=f'Analyse : {m}')
        rows,total,issue=scan(m)
        coverage.append({'zone':g,'marché':m,'total fournisseur':total,'reçus':len(rows),'diagnostic':issue})
        records.extend(dict(row,zone=g,market=m) for row in rows)
    bar.progress(1.,text='Terminé')
    cov=pd.DataFrame(coverage)
    if not records: st.dataframe(cov); st.error('Aucune donnée TradingView. Voir diagnostics HTTP.'); st.stop()
    u=pd.DataFrame(records).drop_duplicates('ticker').copy()
    try: rates=fx()
    except Exception as e: st.warning(f'Conversion FX indisponible : {e}. Seuls les titres EUR sont convertibles.'); rates={'EUR':1.}
    for c in ['market_cap_basic','close','average_volume_30d_calc','average_volume_10d_calc','average_volume_90d_calc',*PERF.values()]: u[c]=pd.to_numeric(u[c],errors='coerce')
    u['average_volume_30d']=u['average_volume_30d_calc'].where(u['average_volume_30d_calc']>0)
    u['volume_source']='30 jours'
    for days in [10,90]:
        candidate=u[f'average_volume_{days}d_calc']
        use=u['average_volume_30d'].isna() & candidate.gt(0)
        u.loc[use,'average_volume_30d']=candidate[use]
        u.loc[use,'volume_source']=f'{days} jours (secours)'
    u.loc[u['average_volume_30d'].isna(),'volume_source']='Indisponible'
    u['fx']=u.currency.map(rates)
    u['cap_eur_est']=u.market_cap_basic*u.fx
    u['turnover_eur_est']=u.close*u.average_volume_30d*u.fx
    u['performance']=u[PERF[months]]
    # Diagnostic independent and sequential eligibility checks.
    checks={
        'Capitalisation disponible':u.cap_eur_est.notna() & (u.cap_eur_est>0),
        'Capitalisation >= minimum':u.cap_eur_est>=cap*1e6,
        'Cours disponible':u.close.notna() & (u.close>0),
        'Volume moyen disponible':u.average_volume_30d.notna() & (u.average_volume_30d>0),
        'Liquidité >= minimum':u.turnover_eur_est>=liquidity,
        'Performance disponible':u.performance.notna(),
    }
    diagnostics=[]
    active=pd.Series(True,index=u.index)
    diagnostics.append({'Étape':'Univers dédoublonné','Restants':int(active.sum()),'Exclus à cette étape':0})
    for label,check in checks.items():
        next_active=active & check.fillna(False)
        diagnostics.append({'Étape':label,'Restants':int(next_active.sum()),
                            'Exclus à cette étape':int(active.sum()-next_active.sum())})
        active=next_active
    valid=u.loc[active].copy()
    diagnostics.append({'Étape':f'Performance > {threshold:g}%','Restants':int((valid.performance>threshold).sum()),
                        'Exclus à cette étape':int((valid.performance<=threshold).sum())})
    diag=pd.DataFrame(diagnostics)
    independent=pd.DataFrame([{'Critère':k,'Réussissent':int(v.fillna(False).sum()),
                               'Échouent':int((~v.fillna(False)).sum())} for k,v in checks.items()])
    describe=u[['market_cap_basic','close','average_volume_30d','cap_eur_est','turnover_eur_est','performance']].describe(percentiles=[.1,.5,.9]).T.reset_index().rename(columns={'index':'Champ'})
    valid['sector']=valid.sector.fillna('Inconnu').replace('','Inconnu'); valid['winner']=valid.performance>threshold
    summary=valid.groupby('sector').agg(analyses=('winner','size'),gagnants=('winner','sum'),performance_mediane=('performance','median')).reset_index()
    summary['% gagnants']=100*summary.gagnants/summary.analyses
    summary=summary.sort_values('% gagnants',ascending=False)
    winners=valid[valid.winner].sort_values('performance',ascending=False)
    st.session_state['result']=(u,valid,winners,summary,cov,months,threshold,diag,independent,describe)
if 'result' in st.session_state:
    u,valid,winners,summary,cov,months,threshold,diag,independent,describe=st.session_state['result']
    a,b,c=st.columns(3); a.metric('Cotations reçues',len(u)); b.metric('Éligibles',len(valid)); c.metric('Gagnants',len(winners))
    st.warning('Capitalisation EUR estimée : convention de devise du fournisseur à confirmer, notamment pour les cotations britanniques en pence. Liquidité estimée = dernier cours × volume moyen 30 jours (secours 10 ou 90 jours, indiqué dans volume_source). Performances fournisseur, non assimilables à un rendement total dividendes réinvestis.')
    with st.expander('Couverture et diagnostics',expanded=True):
        st.dataframe(cov,hide_index=True)
        st.write('Conversions FX manquantes :',int(u.fx.isna().sum()),'Performances manquantes :',int(u.performance.isna().sum()))
        st.markdown('**Entonnoir des critères successifs**')
        st.dataframe(diag,hide_index=True)
        st.markdown('**Critères pris séparément**')
        st.dataframe(independent,hide_index=True)
        st.markdown('**Sources du volume moyen**')
        st.dataframe(u.volume_source.value_counts().rename_axis('Source').reset_index(name='Cotations'),hide_index=True)
        st.markdown('**Distribution des valeurs reçues**')
        st.dataframe(describe,hide_index=True)
        if valid.empty:
            st.error("Aucune action éligible. Consultez les tableaux ci-dessus pour identifier la première exclusion massive et vérifier unités et devises.")
        st.caption("Le diagnostic distingue les exclusions successives des valeurs manquantes et des critères indépendants.")
    st.subheader('Momentum sectoriel'); st.dataframe(summary,hide_index=True)
    if not summary.empty: st.bar_chart(summary.set_index('sector')['% gagnants'])
    st.caption('Dénominateur : cotations éligibles et renseignées, non toutes les sociétés. Doubles cotations possibles.')
    st.subheader('Actions gagnantes'); st.dataframe(winners[['ticker','description','zone','sector','industry','currency','performance','cap_eur_est','turnover_eur_est','volume_source']],hide_index=True)
    st.text_area('Requête presse et analystes à copier dans ChatGPT',f'Analyse les perspectives sectorielles 2027–2028 sur la base de ce screening TradingView sur {months} mois, seuil > {threshold}%. Recherche presse et analystes récents, cite les sources, analyse risques et valorisations et propose une allocation 60% EUR / 40% USD. Couverture: {cov.to_string(index=False)}. Résultats: {summary.to_string(index=False)}.')
    buf=io.BytesIO()
    with pd.ExcelWriter(buf,engine='openpyxl') as w:
        for name,d in [('Univers',u),('Eligibles',valid),('Gagnants',winners),('Secteurs',summary),('Couverture',cov),('Diagnostic_filtre',diag),('Criteres',independent),('Distributions',describe)]: d.to_excel(w,sheet_name=name,index=False)
    st.download_button('Exporter Excel',buf.getvalue(),'momentum_v3_2.xlsx')
