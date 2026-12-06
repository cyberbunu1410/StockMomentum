import io
import time
import pandas as pd
import requests
import streamlit as st
import yfinance as yf
import math

st.set_page_config(page_title='Stock Momentum V3.4', page_icon='📈', layout='wide')
st.title('Stock Momentum V3.4')
st.caption('TradingView Scanner — données potentiellement différées, accès non officiel')
MARKETS={'US':['america'],'UK':['uk'],'EUR':['austria','belgium','bulgaria','croatia','cyprus','estonia','finland','france','germany','greece','ireland','italy','latvia','lithuania','luxembourg','malta','netherlands','portugal','slovakia','slovenia','spain']}
FIELDS=['name','description','exchange','currency','sector','industry','market_cap_basic','close','average_volume_30d_calc','average_volume_10d_calc','average_volume_90d_calc','Perf.1M','Perf.3M','Perf.6M','Perf.Y','isin','recommendation_buy','recommendation_sell','recommendation_hold','recommendation_strong_buy','recommendation_strong_sell','price_target_average','price_target_currency']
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

SUFFIX={'NASDAQ':'','NYSE':'','AMEX':'','NYSEARCA':'','LSE':'.L','EURONEXT':'','EURONEXTPARIS':'.PA','EURONEXTBRUSSELS':'.BR','EURONEXTAMSTERDAM':'.AS','EURONEXTLISBON':'.LS','PAR':'.PA','EPA':'.PA','BRU':'.BR','AMS':'.AS','LIS':'.LS','XETR':'.DE','FWB':'.F','SWB':'.SG','BER':'.BE','HAM':'.HM','MUN':'.MU','DUS':'.DU','MIL':'.MI','BME':'.MC','OMXHEX':'.HE','VIE':'.VI','GPW':'.WA','ATHEX':'.AT','SIX':'.SW','DUB':'.IR'}
def yahoo_symbol(row):
    exchange,sep,name=str(row.ticker).partition(':')
    if not sep or exchange not in SUFFIX or exchange=='EURONEXT':
        return None
    return name.replace('.', '-')+SUFFIX[exchange]

@st.cache_data(ttl=86400,show_spinner=False)
def yahoo_analysts(symbol):
    try:
        info=yf.Ticker(symbol).get_info()
        mean=info.get('recommendationMean')
        count=info.get('numberOfAnalystOpinions')
        score=6-float(mean) if mean is not None and 1<=float(mean)<=5 and count and int(count)>0 else None
        return {'score':score,'count':count,'target':info.get('targetMeanPrice'),'currency':info.get('currency'),'name':info.get('longName') or info.get('shortName'),'status':'OK' if score is not None else 'Pas de consensus'}
    except Exception as e:
        return {'status':str(e)[:250]}

with st.form('filters'):
    groups=st.multiselect('Marchés',list(MARKETS),default=list(MARKETS))
    months=st.selectbox('Période (mois)',list(PERF),index=2)
    threshold=st.number_input('Hausse strictement supérieure (%)',value=30.)
    cap=st.number_input('Capitalisation minimale (millions EUR)',min_value=0.,value=300.)
    liquidity=st.number_input('Liquidité quotidienne estimée minimale (EUR)',min_value=0.,value=500000.)
    submitted=st.form_submit_button('Lancer le screening',type='primary')
if st.button('Vider le cache et actualiser au prochain screening'):
    st.cache_data.clear(); st.session_state.pop('result_v34',None)
if submitted:
    st.session_state.pop('result_v34',None)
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
    u=pd.DataFrame(records).reindex(columns=[*FIELDS,'ticker','zone','market']).drop_duplicates('ticker').copy()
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
    rating_fields=['recommendation_strong_sell','recommendation_sell','recommendation_hold','recommendation_buy','recommendation_strong_buy']
    for field in rating_fields+['price_target_average']:
        u[field]=pd.to_numeric(u[field],errors='coerce')
    votes=u[rating_fields].where(u[rating_fields]>=0)
    u['analyst_count']=votes.sum(axis=1,min_count=5)
    u['analyst_score']=votes.mul([1,2,3,4,5],axis=1).sum(axis=1,min_count=5)/u.analyst_count.where(u.analyst_count>0)
    u['stars']=u.analyst_score.round().clip(1,5).map(lambda x: '★'*int(x)+'☆'*(5-int(x)) if pd.notna(x) else 'N/A')
    target_fx=u.price_target_currency.map(rates)
    u['upside_pct']=100*(u.price_target_average*target_fx/(u.close*u.fx).where(u.close>0)-1)
    # Only merge verified identical security identifiers; never merge by ticker or company name.
    isin=u['isin'].fillna('').astype(str).str.strip().str.upper()
    known=isin.str.fullmatch(r'[A-Z]{2}[A-Z0-9]{9}[0-9]')
    u['security_id']=isin.where(known,'TICKER:'+u.ticker)
    u['listing_count']=u.groupby('security_id').ticker.transform('size')
    u['other_listings']=u.groupby('security_id').ticker.transform(lambda x: ', '.join(sorted(set(x))))
    listings=u.copy()
    # Highest EUR turnover is the representative listing, not highest performance.
    u=u.sort_values(['turnover_eur_est','ticker'],ascending=[False,True],na_position='last').drop_duplicates('security_id').copy()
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
    analyst_summary=valid[valid.winner].groupby('sector').analyst_score.agg(note_moyenne='mean',couverture='count')
    summary=summary.merge(analyst_summary.reset_index(),on='sector',how='left')
    high=valid[valid.winner & valid.analyst_score.notna()].groupby('sector').analyst_score.apply(lambda x:100*(x.round()>=4).mean())
    summary['% notes 4-5']=summary.sector.map(high)
    summary['% gagnants']=100*summary.gagnants/summary.analyses
    summary=summary.sort_values('% gagnants',ascending=False)
    winners=valid[valid.winner].sort_values('performance',ascending=False)
    st.session_state['result_v34']=(u,valid,winners,summary,cov,months,threshold,diag,independent,describe,listings)
if 'result_v34' in st.session_state:
    u,valid,winners,summary,cov,months,threshold,diag,independent,describe,listings=st.session_state['result_v34']
    a,b,c,d=st.columns(4); a.metric('Cotations reçues',len(listings)); b.metric('Titres regroupés',len(u)); c.metric('Éligibles',len(valid)); d.metric('Gagnants',len(winners))
    st.warning('Capitalisation EUR estimée : convention de devise du fournisseur à confirmer, notamment pour les cotations britanniques en pence. Liquidité estimée = dernier cours × volume moyen 30 jours (secours 10 ou 90 jours, indiqué dans volume_source). Performances fournisseur, non assimilables à un rendement total dividendes réinvestis.')
    with st.expander('Couverture et diagnostics',expanded=True):
        st.dataframe(cov,hide_index=True)
        st.write('Conversions FX manquantes :',int(u.fx.isna().sum()),'Performances manquantes :',int(u.performance.isna().sum()))
        st.write('Cotations regroupées :',len(listings)-len(u),'ISIN disponibles :',int((~listings.security_id.str.startswith('TICKER:')).sum()),'Gagnants avec consensus :',int(winners.analyst_score.notna().sum()))
        st.markdown('**Disponibilité des champs analystes et ISIN**')
        optional=FIELDS[FIELDS.index('isin'):]
        st.dataframe(pd.DataFrame({'Champ':optional,'Valeurs disponibles':[int(listings[c].notna().sum()) for c in optional]}),hide_index=True)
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
    st.subheader('Enrichissement analystes Yahoo Finance')
    st.caption('Traitement par lots des gagnantes sans consensus. Correspondance par place et symbole ; vérifier le nom Yahoo avant utilisation.')
    if 'analyst_status' not in winners:
        winners['analyst_status']='Non traité'
        winners['analyst_source']=winners.analyst_score.notna().map({True:'TradingView',False:'N/A'})
        winners['yahoo_symbol']=''
        winners['yahoo_name']=''
    batch_size=st.selectbox('Taille du lot',[10,25,50,100],index=1)
    if st.button('Enrichir avec les recommandations des analystes'):
        pending=winners[winners.analyst_score.isna() & winners.analyst_status.eq('Non traité')].head(batch_size)
        progress=st.progress(0)
        try: target_rates=fx()
        except Exception: target_rates={'EUR':1.}
        for i,(idx,row) in enumerate(pending.iterrows()):
            symbol=yahoo_symbol(row)
            result=yahoo_analysts(symbol) if symbol else {'status':'Place non reconnue'}
            winners.at[idx,'yahoo_symbol']=symbol or ''
            winners.at[idx,'yahoo_name']=result.get('name') or ''
            winners.at[idx,'analyst_status']=result['status']
            if result.get('score') is not None:
                score=result['score']
                winners.at[idx,'analyst_score']=score
                winners.at[idx,'stars']='★'*int(round(score))+'☆'*(5-int(round(score)))
                winners.at[idx,'analyst_count']=result.get('count')
                winners.at[idx,'analyst_source']='Yahoo Finance'
                target=result.get('target')
                currency=result.get('currency')
                if target is not None and currency in target_rates and pd.notna(row.fx) and row.close>0:
                    winners.at[idx,'price_target_average']=target
                    winners.at[idx,'price_target_currency']=currency
                    winners.at[idx,'upside_pct']=100*(target*target_rates[currency]/(row.close*row.fx)-1)
            progress.progress((i+1)/len(pending))
            time.sleep(.3)
            if '429' in result['status'] or 'rate limit' in result['status'].lower(): 
                st.warning('Yahoo limite les requêtes. Lot interrompu.')
                break
        for c in ['analyst_score','stars','analyst_count','price_target_average','price_target_currency','upside_pct']:
            valid.loc[winners.index,c]=winners[c]
        summary['note_moyenne']=summary.sector.map(winners.groupby('sector').analyst_score.mean())
        summary['couverture']=summary.sector.map(winners.groupby('sector').analyst_score.count()).fillna(0)
        summary['% notes 4-5']=summary.sector.map(winners[winners.analyst_score.notna()].groupby('sector').analyst_score.apply(lambda x:100*(x.round()>=4).mean()))
        st.session_state['result_v34']=(u,valid,winners,summary,cov,months,threshold,diag,independent,describe,listings)
    st.write('Consensus disponibles :',int(winners.analyst_score.notna().sum()),'/',len(winners))
    st.dataframe(winners.analyst_status.value_counts().rename_axis('Statut').reset_index(name='Nombre'),hide_index=True)
    st.subheader('Momentum sectoriel'); st.dataframe(summary,hide_index=True)
    if not summary.empty: st.bar_chart(summary.set_index('sector')['% gagnants'])
    st.caption('Dénominateur : titres éligibles regroupés par ISIN disponible. Sans ISIN, les cotations restent distinctes. Classes d’actions différentes restent distinctes.')
    st.subheader('Actions gagnantes')
    min_stars=st.slider('Minimum étoiles (0 = toutes)',0,5,0)
    min_analysts=st.number_input('Minimum analystes',min_value=0,value=0,step=1)
    shown=winners.copy()
    if min_stars: shown=shown[shown.analyst_score.round()>=min_stars]
    if min_analysts: shown=shown[shown.analyst_count>=min_analysts]
    st.dataframe(shown[['ticker','description','zone','sector','industry','currency','performance','stars','analyst_count','analyst_source','analyst_status','yahoo_symbol','yahoo_name','price_target_average','price_target_currency','upside_pct','cap_eur_est','turnover_eur_est','listing_count','other_listings','isin','volume_source']],hide_index=True)
    st.caption('Consensus : moyenne pondérée TradingView ou score Yahoo inversé (6 − recommendationMean). N/A si données incomplètes ou absentes. Objectif et potentiel uniquement si devises connues. Les filtres analystes ne changent pas le momentum sectoriel.')
    st.text_area('Requête presse et analystes à copier dans ChatGPT',f'Analyse les perspectives sectorielles 2027–2028 sur la base de ce screening TradingView sur {months} mois, seuil > {threshold}%. Recherche presse et analystes récents, cite les sources, analyse risques et valorisations et propose une allocation 60% EUR / 40% USD. Couverture: {cov.to_string(index=False)}. Résultats: {summary.to_string(index=False)}.')
    buf=io.BytesIO()
    with pd.ExcelWriter(buf,engine='openpyxl') as w:
        for name,d in [('Cotations',listings),('Univers',u),('Eligibles',valid),('Gagnants',winners),('Secteurs',summary),('Couverture',cov),('Diagnostic_filtre',diag),('Criteres',independent),('Distributions',describe)]: d.to_excel(w,sheet_name=name,index=False)
    st.download_button('Exporter Excel',buf.getvalue(),'momentum_v3_4.xlsx')
