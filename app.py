import io
import time
import pandas as pd
import requests
import streamlit as st
import statistics
import re
import json
import xml.etree.ElementTree as ET
from urllib.parse import quote
import math

st.set_page_config(page_title='Stock Momentum V4.8', page_icon='📈', layout='wide')
st.title('Stock Momentum V4.8')
st.caption('TradingView Scanner — données potentiellement différées, accès non officiel')
MARKETS={'US':['america'],'UK':['uk'],'EUR':['austria','belgium','bulgaria','croatia','cyprus','estonia','finland','france','germany','greece','ireland','italy','latvia','lithuania','luxembourg','malta','netherlands','portugal','slovakia','slovenia','spain']}
FIELDS=['name','description','exchange','currency','sector','industry','market_cap_basic','close','average_volume_30d_calc','average_volume_10d_calc','average_volume_90d_calc','Perf.1M','Perf.3M','Perf.6M','Perf.Y','isin','recommendation_buy','recommendation_sell','recommendation_hold','recommendation_strong_buy','recommendation_strong_sell','price_target_average','price_target_currency']
PERF={1:'Perf.1M',3:'Perf.3M',6:'Perf.6M',12:'Perf.Y'}

@st.cache_data(ttl=3600,max_entries=24)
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

US={'NASDAQ','NYSE','AMEX','NYSEARCA'}
def key_for(name):
    try: return st.secrets.get(name,'')
    except Exception: return ''

def get_json(url,params):
    r=requests.get(url,params=params,timeout=12); r.raise_for_status()
    return r.json()


EXTRA_METRICS=['pe','forward_pe','ev_ebitda','fcf_yield_pct','net_debt_ebitda','float_shares','float_pct','pb','roe_pct','operating_margin_pct','quote_price','quote_currency','quote_date','target_mean','target_currency','target_upside_pct','fundamental_sources']
@st.cache_data(ttl=86400,max_entries=1)
def sec_tickers(agent):
    r=requests.get('https://www.sec.gov/files/company_tickers_exchange.json',headers={'User-Agent':agent},timeout=15);r.raise_for_status()
    x=r.json()
    return {str(z['ticker']).upper():int(z['cik']) for z in [dict(zip(x['fields'],v)) for v in x['data']]}

def sec_facts(symbol,agent):
    cik=sec_tickers(agent).get(symbol.upper())
    if not cik: return {}
    url=f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json'
    r=requests.get(url,headers={'User-Agent':agent},timeout=15);r.raise_for_status()
    facts=r.json()['facts'].get('us-gaap',{})
    def annual(tags):
        for tag in tags:
            entries=facts.get(tag,{}).get('units',{}).get('USD',[])
            valid=[x for x in entries if x.get('form') in ('10-K','10-K/A') and x.get('start') and 330<=(pd.Timestamp(x['end'])-pd.Timestamp(x['start'])).days<=400]
            if valid:
                x=max(valid,key=lambda z:(z['end'],z.get('filed','')))
                return x['val'],x['end']
        return None,None
    cfo,d=annual(['NetCashProvidedByUsedInOperatingActivities'])
    capex,e=annual(['PaymentsToAcquirePropertyPlantAndEquipment','PaymentsToAcquireProductiveAssets'])
    return {'annual_fcf':cfo-capex if cfo is not None and capex is not None and d==e else None,'date':d,'currency':'USD','filing_url':url} if d else {}

def tv_extra(ticker):
    fields={'price_earnings_ttm':'pe','price_earnings_forward_fy':'forward_pe','enterprise_value_ebitda_ttm':'ev_ebitda','price_book_fq':'pb','float_shares_outstanding':'float_shares','total_shares_outstanding':'shares','free_cash_flow_ttm':'fcf','market_cap_basic':'market_cap','net_debt_fq':'net_debt','ebitda_ttm':'ebitda','return_on_equity_fq':'roe_pct','operating_margin_ttm':'operating_margin_pct','close':'quote_price','currency':'quote_currency','price_target_average':'target_mean','price_target_currency':'target_currency'}
    def batch(names):
        r=requests.post('https://scanner.tradingview.com/global/scan',json={'symbols':{'tickers':[ticker],'query':{'types':[]}},'columns':names,'range':[0,1]},timeout=10)
        if r.status_code==400 and len(names)>1:
            mid=len(names)//2
            return {**batch(names[:mid]),**batch(names[mid:])}
        if r.status_code==400: return {}
        r.raise_for_status()
        data=r.json().get('data',[])
        return dict(zip([fields[k] for k in names],data[0]['d'])) if data else {}
    return {k:v for k,v in batch(list(fields)).items() if v is not None}

def enrich_metrics(row,results):
    out={}; provenance={}
    for x in results:
        for k in EXTRA_METRICS:
            if (k not in out or (k in ('quote_price','quote_currency','quote_date') and x.get('quote_date') and x.get('source')=='Finnhub quote')) and x.get(k) is not None and k!='fundamental_sources':
                out[k]=x[k];provenance[k]=x['source']
        def ratio(k,a,b,m=1):
            av=number(x.get(a));bv=number(x.get(b))
            if k not in out and av is not None and bv is not None and bv>0:
                out[k]=m*av/bv;provenance[k]=x['source']
        ratio('fcf_yield_pct','fcf','market_cap',100)
        ratio('net_debt_ebitda','net_debt','ebitda')
        ratio('float_pct','float_shares','shares',100)
        if x.get('source')=='SEC EDGAR' and row.currency=='USD' and 'fcf_yield_pct' not in out:
            f=number(x.get('annual_fcf'));cap=number(row.market_cap_basic)
            if f is not None and cap and cap>0:
                out['fcf_yield_pct']=100*f/cap;provenance['fcf_yield_pct']='SEC annual FCF / TradingView market cap (not TTM)'
    if 'quote_price' not in out:
        out.update(quote_price=row.close,quote_currency=row.currency);provenance['quote_price']='TradingView screening (possibly delayed)'
    if 'target_mean' not in out and pd.notna(row.price_target_average):
        out.update(target_mean=row.price_target_average,target_currency=row.price_target_currency);provenance['target_mean']='TradingView screening'
    p=number(out.get('quote_price'));t=number(out.get('target_mean'))
    if p and p>0 and t and out.get('quote_currency')==out.get('target_currency'):
        out['target_upside_pct']=100*(t/p-1)
    out['fundamental_sources']=json.dumps(provenance,ensure_ascii=False)
    return out


@st.cache_data(ttl=3600,show_spinner=False,max_entries=500)
def research(ticker,name,keys):
    exchange,_,symbol=ticker.partition(':')
    results=[]
    def run(source,url,fn):
        try:
            data=fn()
            results.append(dict(source=source,url=url,status='OK' if data else 'Aucune donnée',**(data or {})))
        except Exception as e:
            results.append(dict(source=source,url=url,status='HTTP '+str(e.response.status_code) if isinstance(e,requests.HTTPError) and e.response is not None else type(e).__name__))
    def finnhub():
        a=get_json('https://finnhub.io/api/v1/stock/recommendation',{'symbol':symbol,'token':keys['FINNHUB_API_KEY']})
        if not isinstance(a,list) or not a: return {}
        x=max(a,key=lambda z:z.get('period',''))
        votes=[x.get(k,0) for k in ['strongSell','sell','hold','buy','strongBuy']]
        n=sum(votes)
        return {'consensus':sum((i+1)*v for i,v in enumerate(votes))/n,'count':n,'date':x.get('period')} if n else {}
    def alpha():
        x=get_json('https://www.alphavantage.co/query',{'function':'OVERVIEW','symbol':symbol,'apikey':keys['ALPHA_VANTAGE_API_KEY']})
        if not x.get('Symbol'): return {}
        votes=[float(x.get(k,0) or 0) for k in ['AnalystRatingStrongSell','AnalystRatingSell','AnalystRatingHold','AnalystRatingBuy','AnalystRatingStrongBuy']]
        n=sum(votes)
        return {'consensus':sum((i+1)*v for i,v in enumerate(votes))/n if n else None,'count':n or None,'target':x.get('AnalystTargetPrice'),'currency':x.get('Currency'),'growth':x.get('QuarterlyRevenueGrowthYOY'),'margin':x.get('ProfitMargin'),'pe':x.get('PERatio'),'forward_pe':x.get('ForwardPE'),'ev_ebitda':x.get('EVToEBITDA'),'pb':x.get('PriceToBookRatio'),'target_mean':x.get('AnalystTargetPrice'),'target_currency':x.get('Currency'),'date':x.get('LatestQuarter')}
    def fmp():
        x=get_json('https://financialmodelingprep.com/stable/grades-consensus',{'symbol':symbol,'apikey':keys['FMP_API_KEY']})
        if not isinstance(x,list) or not x: return {}
        votes=[x[0].get(k,0) for k in ['strongSell','sell','hold','buy','strongBuy']]
        n=sum(votes)
        return {'consensus':sum((i+1)*v for i,v in enumerate(votes))/n,'count':n} if n else {}
    def news():
        q='"'+name+'" stock'
        r=requests.get('https://news.google.com/rss/search',params={'q':q+' when:30d','hl':'en-US','gl':'US','ceid':'US:en'},timeout=12);r.raise_for_status()
        items=ET.fromstring(r.content).findall('./channel/item')[:10]
        return {'headlines':[{'title':i.findtext('title'),'url':i.findtext('link'),'date':i.findtext('pubDate')} for i in items]} if items else {}
    def gdelt():
        x=get_json('https://api.gdeltproject.org/api/v2/doc/doc',{'query':'"'+name.replace('"','')+'"','mode':'artlist','format':'json','maxrecords':10,'timespan':'30d'})
        return {'headlines':[{'title':a.get('title'),'url':a.get('url'),'date':a.get('seendate')} for a in x.get('articles',[])]} if x.get('articles') else {}
    run('TradingView fundamentals','https://www.tradingview.com/',lambda:tv_extra(ticker))
    if exchange in US:
        if keys.get('SEC_USER_AGENT'):
            run('SEC EDGAR','https://data.sec.gov/',lambda:sec_facts(symbol,keys['SEC_USER_AGENT']))
        else: results.append(dict(source='SEC EDGAR',url='https://data.sec.gov/',status='Configurer SEC_USER_AGENT (nom et email de contact)'))
        if keys.get('FINNHUB_API_KEY'):
            def quote_fh():
                x=get_json('https://finnhub.io/api/v1/quote',{'symbol':symbol,'token':keys['FINNHUB_API_KEY']})
                return {'quote_price':x['c'],'quote_currency':'USD','quote_date':pd.Timestamp(x['t'],unit='s',tz='UTC').isoformat()} if x.get('c',0)>0 and x.get('t') else {}
            run('Finnhub quote','https://finnhub.io/docs/api/quote',quote_fh)
            def metrics_fh():
                x=get_json('https://finnhub.io/api/v1/stock/metric',{'symbol':symbol,'metric':'all','token':keys['FINNHUB_API_KEY']}).get('metric',{})
                return {k:x[v] for k,v in {'pe':'peTTM','pb':'pbQuarterly','roe_pct':'roeTTM','operating_margin_pct':'operatingMarginTTM'}.items() if x.get(v) is not None}
            run('Finnhub metrics','https://finnhub.io/docs/api/basic-financials',metrics_fh)
        if keys.get('TWELVE_DATA_API_KEY'):
            def twelve():
                x=get_json('https://api.twelvedata.com/quote',{'symbol':symbol,'apikey':keys['TWELVE_DATA_API_KEY']})
                return {'quote_price':x['close'],'quote_currency':x.get('currency'),'quote_date':x.get('datetime')} if x.get('close') else {}
            run('Twelve Data','https://twelvedata.com/docs',twelve)
        for source,key,url,fn in [('Finnhub','FINNHUB_API_KEY','https://finnhub.io/docs/api/recommendation-trends',finnhub),('Alpha Vantage','ALPHA_VANTAGE_API_KEY','https://www.alphavantage.co/documentation/',alpha),('FMP','FMP_API_KEY','https://site.financialmodelingprep.com/',fmp)]:
            if keys.get(key): run(source,url,fn)
            else: results.append(dict(source=source,url=url,status='Clé absente'))
    else:
        results.append(dict(source='API consensus US',status='Place non couverte par ce connecteur',url=''))
    run('Google News RSS','https://news.google.com/',news)
    run('GDELT','https://www.gdeltproject.org/',gdelt)
    return results

def number(x):
    try:
        v=float(x)
        return v if math.isfinite(v) else None
    except (ValueError,TypeError): return None

def headline_sentiment(results):
    positive=r'\b(beat[s]? estimates|raises? guidance|upgrade[ds]?|record profit|record revenue|profit rises|strong growth|wins? contract|above expectations|raises? outlook|surpasses expectations)\b'
    negative=r'\b(miss(es|ed)? estimates|cuts? guidance|downgrade[ds]?|profit warning|profit falls|revenue falls|below expectations|cuts? outlook|bankruptcy|fraud investigation|misses expectations)\b'
    seen=set(); pos=neg=0
    for source in results:
        for h in source.get('headlines',[]):
            title=str(h.get('title') or '').lower()
            normalized=re.sub(r'[^a-z0-9 ]','',title.split(' - ')[0]).strip()
            if not normalized or normalized in seen: continue
            seen.add(normalized)
            p=bool(re.search(positive,title)); n=bool(re.search(negative,title))
            if p and not n: pos+=1
            if n and not p: neg+=1
    score=50+50*(pos-neg)/(pos+neg) if pos+neg>=2 else None
    return score,pos,neg,len(seen)

def assess(row,results):
    scores={}; notes=[]; counts=[]
    consensus=[number(x.get('consensus')) for x in results]
    consensus=[v for v in consensus if v is not None and 1<=v<=5]
    if pd.notna(row.analyst_score): consensus.append(float(row.analyst_score))
    for x in results:
        n=number(x.get('count'))
        if n is not None and n>0: counts.append(n)
    if pd.notna(row.analyst_count): counts.append(float(row.analyst_count))
    rating=statistics.median(consensus) if consensus else None
    if rating is not None:
        scores['consensus']=(rating-1)*25
        notes.append('Consensus favorable' if rating>=3.7 else 'Consensus réservé' if rating<2.8 else 'Consensus partagé')
    for x in results:
        target=number(x.get('target'))
        if target and x.get('currency')==row.currency and row.close>0:
            upside=100*(target/row.close-1)
            scores['potentiel']=max(0,min(100,50+upside*2))
            notes.append(f'Potentiel objectif {upside:+.1f} %')
        growth=number(x.get('growth')); margin=number(x.get('margin'))
        if growth is not None and margin is not None:
            scores['croissance']=max(0,min(100,50+100*growth+50*margin))
            notes.append(f'Croissance CA {growth:+.1%}, marge {margin:.1%}')
        pe=number(x.get('pe'))
        if pe is not None and pe>0:
            scores['valorisation']=max(0,min(100,100-2*pe))
            notes.append(f'PER {pe:.1f} (non ajusté au secteur)')
    news_score,pos,neg,headline_count=headline_sentiment(results)
    if news_score is not None:
        scores['presse']=news_score
        notes.append(f'Titres de presse : {pos} signaux favorables, {neg} défavorables')
    weights={'consensus':30,'potentiel':20,'croissance':15,'valorisation':10,'presse':5}
    coverage=sum(weights[k] for k in scores)
    score=sum(weights[k]*v for k,v in scores.items())/coverage if coverage>=60 else None
    stars=5 if score is not None and score>=80 else 4 if score is not None and score>=65 else 3 if score is not None and score>=45 else 2 if score is not None and score>=25 else 1 if score is not None else 0
    press_label='Non concluant' if news_score is None else 'Favorable' if news_score>60 else 'Défavorable' if news_score<40 else 'Mitigé'
    if score is None:
        notes.append('Surveillance uniquement : données financières insuffisantes pour une recommandation achat/vente')
    return dict(news_score=news_score,news_sentiment=press_label,news_positive=pos,news_negative=neg,headline_count=headline_count,analyst_score=rating,analyst_count=max(counts) if counts else None,stars='★'*round(rating)+'☆'*(5-round(rating)) if rating else 'N/A',investment_score=score,investment_stars='★'*stars+'☆'*(5-stars) if stars else 'N/A',coverage_pct=coverage,recommendation=({5:'Strong Buy',4:'Buy',3:'Hold',2:'Sell',1:'Strong Sell'}.get(stars,'Données insuffisantes')+' — '+('; '.join(notes) or 'Aucun indicateur exploitable')),sources_ok=sum(x['status']=='OK' for x in results),sources_json=json.dumps(results,ensure_ascii=False))

SECTORS=['Commercial Services','Communications','Consumer Durables','Consumer Non-Durables','Consumer Services','Distribution Services','Electronic Technology','Energy Minerals','Finance','Health Services','Health Technology','Industrial Services','Miscellaneous','Non-Energy Minerals','Process Industries','Producer Manufacturing','Retail Trade','Technology Services','Transportation','Utilities','Inconnu']
with st.form('filters'):
    groups=st.multiselect('Marchés',list(MARKETS),default=list(MARKETS))
    initial_sectors=st.multiselect('Secteurs (vide = tous)',sorted(set(SECTORS+st.session_state.get('known_sectors',[]))))
    months=st.selectbox('Période (mois)',list(PERF),index=2)
    threshold=st.number_input('Hausse strictement supérieure (%)',value=30.)
    cap=st.number_input('Capitalisation minimale (millions EUR)',min_value=0.,value=300.)
    liquidity=st.number_input('Liquidité quotidienne estimée minimale (EUR)',min_value=0.,value=500000.)
    submitted=st.form_submit_button('Lancer le screening',type='primary')
if st.button('Vider le cache et actualiser au prochain screening'):
    st.cache_data.clear(); st.session_state.pop('result_v45',None)
if submitted:
    for k in ['job_v45','prompt_v45','ai_checked_v45']: st.session_state.pop(k,None)
    st.session_state.pop('checked_v45',None)
    st.session_state.pop('export_v45',None)
    st.session_state.pop('result_v45',None)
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
    u['sector']=u.sector.fillna('Inconnu').replace('','Inconnu')
    st.session_state['known_sectors']=sorted(u.sector.unique().tolist())
    checks={
        'Secteurs sélectionnés':u.sector.isin(initial_sectors) if initial_sectors else pd.Series(True,index=u.index),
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
    st.session_state['result_v45']=(u,valid,winners,summary,cov,months,threshold,diag,independent,describe,listings)
if 'result_v45' in st.session_state:
    u,valid,winners,summary,cov,months,threshold,diag,independent,describe,listings=st.session_state['result_v45']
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
    st.subheader('Recherche multisource gratuite')
    keys={k:key_for(k) for k in ['FINNHUB_API_KEY','ALPHA_VANTAGE_API_KEY','FMP_API_KEY','SEC_USER_AGENT','TWELVE_DATA_API_KEY']}
    st.write('API configurées :',', '.join(k for k,v in keys.items() if v) or 'Aucune — actualités publiques uniquement')
    for c in ['investment_score','investment_stars','coverage_pct','recommendation','sources_ok','sources_json','news_score','news_sentiment','news_positive','news_negative','headline_count']:
        if c not in winners: winners[c]=None
    for c in EXTRA_METRICS:
        if c not in winners: winners[c]=None
    sectors=sorted(winners.sector.dropna().unique().tolist())
    chosen_sectors=st.multiselect('Filtrer par secteur (vide = tous)',sectors,key='sector_v45')
    scope=winners[winners.sector.isin(chosen_sectors)] if chosen_sectors else winners
    page_size=100
    pages=max(1,(len(scope)+page_size-1)//page_size)
    page=st.number_input('Page de sélection',min_value=1,max_value=pages,value=1,step=1,key='page_v45_'+str(chosen_sectors))
    selection=scope.iloc[(page-1)*page_size:page*page_size][['ticker','description','zone','sector','performance']].copy()
    selection_key='checked_v45'
    checked=set(st.session_state.get(selection_key,[]))
    selection.insert(0,'Analyser',selection.ticker.isin(checked))
    edited=st.data_editor(selection,hide_index=True,disabled=[c for c in selection.columns if c!='Analyser'],column_config={'Analyser':st.column_config.CheckboxColumn('Analyser',default=False)},key=f'selection_v45_{chosen_sectors}_{page}')
    checked.difference_update(selection.ticker.tolist())
    checked.update(edited.loc[edited.Analyser,'ticker'].tolist())
    st.session_state[selection_key]=list(checked)
    selected=scope[scope.ticker.isin(checked)]
    pending=selected if not selected.empty else scope
    st.write('Titres cochés dans le filtre :',len(selected),'— Titres à analyser :',len(pending))
    st.caption('Sans case cochée, tous les titres des secteurs sélectionnés seront analysés, toutes pages confondues.')
    if st.button('Lancer la recherche',disabled=pending.empty):
        st.session_state['job_v45']={'ids':pending.index.tolist(),'done':[],'elapsed':0.,'running':True,'errors':0}
        st.session_state.pop('export_v45',None)
    job=st.session_state.get('job_v45')
    if job:
        total=len(job['ids'])
        left=len(job['ids'])-len(job['done'])
        c1,c2=st.columns(2)
        if c1.button('Reprendre la recherche',disabled=left==0):
            job['running']=True
        if c2.button('Arrêter',disabled=left==0):
            job['running']=False
        progress=st.progress(len(job['done'])/max(1,total))
        status=st.empty()
        def show_progress():
            n=len(job['done'])
            eta=job['elapsed']*(total-n)/n if n else 0
            progress.progress(n/max(1,total),text=f'News et analystes : {n}/{total} ({100*n/max(1,total):.0f} %)')
            status.write(f'Écoulé : {job["elapsed"]:.0f} s | Restant estimé : {eta:.0f} s | Erreurs : {job["errors"]}')
        show_progress()
        if job['running'] and left:
            for idx in job['ids']:
                if idx in job['done']: continue
                row=winners.loc[idx]
                started=time.monotonic()
                status.write(f'Recherche news et analystes : {row.ticker}')
                try:
                    results=research(row.ticker,str(row.description),keys)
                    for k,v in {**assess(row,results),**enrich_metrics(row,results)}.items(): winners.at[idx,k]=v
                except Exception as e:
                    job['errors']+=1
                    winners.at[idx,'recommendation']='Erreur : '+type(e).__name__
                job['done'].append(idx)
                job['elapsed']+=time.monotonic()-started
                st.session_state['job_v45']=job
                st.session_state['result_v45']=(u,valid,winners,summary,cov,months,threshold,diag,independent,describe,listings)
                show_progress()
                time.sleep(1)
            job['running']=False
        summary['note_moyenne']=summary.sector.map(winners.groupby('sector').analyst_score.mean())
        summary['couverture']=summary.sector.map(winners.groupby('sector').analyst_score.count()).fillna(0)
        summary['% notes 4-5']=summary.sector.map(winners[winners.analyst_score.notna()].groupby('sector').analyst_score.apply(lambda x:100*(x.round()>=4).mean()))
        st.session_state['result_v45']=(u,valid,winners,summary,cov,months,threshold,diag,independent,describe,listings)
    st.write('Titres traités :',int(winners.sources_json.notna().sum()),'/',len(winners))
    with st.expander('Data Sources et actualités'):
        logs=[]
        for _,row in winners[winners.sources_json.notna()].iterrows():
            for item in json.loads(row.sources_json):
                logs.append({'ticker':row.ticker,'source':item['source'],'statut':item['status'],'url':item['url']})
        st.dataframe(pd.DataFrame(logs))
        choices=winners[winners.sources_json.notna()].ticker.tolist()
        if choices:
            selected=st.selectbox('Détail du titre',choices)
            for item in json.loads(winners.loc[winners.ticker.eq(selected),'sources_json'].iloc[0]):
                st.write(item['source'],item['status'])
                for h in item.get('headlines',[]):
                    st.write(h.get('date'),h.get('title'),h.get('url'))
    st.subheader('Momentum sectoriel'); st.dataframe(summary,hide_index=True)
    if not summary.empty: st.bar_chart(summary.set_index('sector')['% gagnants'])
    st.caption('Dénominateur : titres éligibles regroupés par ISIN disponible. Sans ISIN, les cotations restent distinctes. Classes d’actions différentes restent distinctes.')
    st.subheader('Actions gagnantes')
    st.caption('Cours potentiellement différés. Sources des fondamentaux par champ dans fundamental_sources. Aucun spread M&A estimé sans offre officielle vérifiée.')
    st.write('Gagnants cotés EUR :',int(winners.currency.eq('EUR').sum()),'— Titres EUR éligibles :',int(valid.currency.eq('EUR').sum()))
    min_stars=st.slider('Minimum étoiles (0 = toutes)',0,5,0)
    min_analysts=st.number_input('Minimum analystes',min_value=0,value=0,step=1)
    shown=winners[winners.sector.isin(chosen_sectors)].copy() if chosen_sectors else winners.copy()
    if min_stars: shown=shown[shown.analyst_score.round()>=min_stars]
    if min_analysts: shown=shown[shown.analyst_count>=min_analysts]
    result_pages=max(1,(len(shown)+99)//100)
    result_page=st.number_input('Page des résultats',min_value=1,max_value=result_pages,value=1,step=1,key=f'result_page_{chosen_sectors}_{min_stars}_{min_analysts}')
    final_table=shown.iloc[(result_page-1)*100:result_page*100][['ticker','description','zone','sector','industry','currency','performance','stars','analyst_count','investment_score','investment_stars','coverage_pct','news_score','news_sentiment','news_positive','news_negative','headline_count','recommendation','sources_ok','price_target_average','price_target_currency','upside_pct','cap_eur_est','turnover_eur_est','listing_count','other_listings','isin','volume_source',*EXTRA_METRICS]].copy()
    ai_checked=set(st.session_state.get('ai_checked_v45',[]))
    final_table.insert(0,'IA',final_table.ticker.isin(ai_checked))
    final_edit=st.data_editor(final_table,hide_index=True,disabled=[c for c in final_table if c!='IA'],key=f'ai_table_v45_{result_page}_{chosen_sectors}_{min_stars}_{min_analysts}')
    ai_checked.difference_update(final_table.ticker.tolist())
    ai_checked.update(final_edit.loc[final_edit.IA,'ticker'].tolist())
    st.session_state['ai_checked_v45']=list(ai_checked)
    st.caption('Consensus : médiane des fournisseurs disponibles, nombre maximal (non additionné). Score expérimental si couverture >=60 %. Sentiment presse expérimental : règles lexicales anglaises sur titres uniquement, au moins deux signaux explicites. Ce score ne constitue pas un avis d’analyste. Les filtres analystes ne changent pas le momentum sectoriel.')
    ai_scope=shown[shown.ticker.isin(ai_checked)]
    if ai_scope.empty: ai_scope=shown
    st.write(f'Prompt IA : {len(ai_scope)} titres (sans sélection : tous les titres filtrés)')
    if st.button('Générer le prompt IA',disabled=ai_scope.empty):
        cols=['ticker','description','sector','industry','currency','performance','analyst_score','analyst_count','investment_score','recommendation','sources_json',*EXTRA_METRICS]
        st.session_state['prompt_v45']=(
            """MISSION : agis comme un analyste financier indépendant. Produis une analyse approfondie, actualisée et critique des actions présélectionnées par Stock Momentum. Le screening est un point de départ quantitatif, pas une recommandation ni une base fondamentale exhaustive.

RECHERCHE EXTERNE OBLIGATOIRE : utilise le web pour compléter et vérifier les données, notamment auprès des rapports annuels et trimestriels, relations investisseurs, publications réglementaires, bourses et presse financière fiable. Une valeur nulle, un score absent, une API HTTP 402 ou une clé absente signifie donnée indisponible, jamais une valeur économique nulle. Si tu ne peux pas accéder au web, indique cette limitation et ne fabrique aucune donnée.

1. SECTEURS : tendances macroéconomiques, démographiques, géopolitiques, réglementaires et technologiques, croissance attendue, cyclicité, innovations récentes, disruption, investissements, M&A, faillites, krachs et fortes corrections récentes, causes et risques de contagion.
2. CHAQUE ACTION : identité et place de cotation, devise, cours et date, modèle économique, avantages compétitifs, concurrents, parts de marché si disponibles, dernières actualités et résultats, croissance du CA et BPA, marges, flux de trésorerie disponible, dette nette, liquidité, dilution, guidance, valorisation historique et relative (PER, EV/EBITDA, rendement FCF selon pertinence), consensus et objectifs de cours récents, révisions et dispersion des analystes. Recherche activement les fondamentaux manquants.
3. MOMENTUM : explique les catalyseurs de la hausse, distingue amélioration fondamentale, revalorisation, spéculation et événements exceptionnels. Évalue le risque de retournement, la durabilité du momentum et le potentiel résiduel. Ne confonds pas performance passée et rendement futur.
4. CONCURRENCE : compare chaque titre à des pairs pertinents, y compris hors screening. Identifie les alternatives éventuellement supérieures et explique pourquoi, en les distinguant des titres présélectionnés.
5. AVIS : scénarios baissier, central et haussier à 12 et 24 mois, hypothèses explicites, potentiel et risque de perte si estimables, catalyseurs, signaux d'invalidation, avis argumenté (acheter, renforcer, conserver, surveiller, éviter), niveau de conviction et classement rendement/risque. Ne force pas un avis si les données sont insuffisantes.
6. PORTEFEUILLE : objectif global indicatif 60% EUR / 40% USD en devises de cotation, distinct de l'exposition économique réelle aux devises. Ne force pas cette allocation dans une sélection déséquilibrée. Présente d'abord les meilleures opportunités indépendamment de la devise, puis la faisabilité de l'objectif, les écarts et des alternatives hors screening à rechercher si nécessaire. Ne suppose pas connaître les positions existantes. Évite les concentrations excessives et justifie les pondérations éventuelles.
7. LIVRABLE SYNTHÉTIQUE ET DÉCISIONNEL : effectue une recherche approfondie mais restitue uniquement les conclusions utiles à la décision, sans longues fiches ni répétitions. Commence par une synthèse exécutive de 5 à 8 points maximum, puis une synthèse sectorielle en tableau. Présente tous les titres dans un tableau comparatif classé par attractivité rendement/risque : nom, ticker, devise, momentum, recommandation propre de l'IA (Strong Buy / Buy / Hold / Sell / Strong Sell, ou données insuffisantes), conviction sur 5, potentiel central à 12 et 24 mois en %, risque (faible/modéré/élevé), principal catalyseur, principal risque, justification en deux phrases maximum et sources datées. Distingue clairement ton avis du consensus des analystes. Ne donne pas de potentiel chiffré sans hypothèses et données suffisantes. Pour les meilleures opportunités seulement, résume les scénarios baissier/central/haussier et les conditions d'entrée ou d'invalidation. Termine par un TOP 5 (ou moins si les opportunités sont insuffisantes), les titres à éviter, les alternatives hors screening et une proposition d'allocation indicative avec pondérations, sans forcer la contrainte de devises. Cite les liens et dates des sources, distingue faits, estimations et opinions. Ne présente pas les scores expérimentaux comme des avis professionnels. Vise une lecture de 5 à 10 minutes, hors tableau et sources si la liste est longue. Ne supprime aucun titre silencieusement.

DONNÉES DE PRÉSÉLECTION (à vérifier et enrichir, non exhaustives) :
"""
            +f'Screening sur {months} mois, seuil {threshold}%. Données collectées :\\n'
            +ai_scope[cols].to_json(orient='records',force_ascii=False)
            +'\\nMomentum sectoriel : '+summary.to_json(orient='records',force_ascii=False))
    if 'prompt_v45' in st.session_state:
        st.code(st.session_state['prompt_v45'],language=None)
        st.download_button('Télécharger le prompt IA',st.session_state['prompt_v45'],'analyse_ia.txt')
    if st.button('Préparer export Excel (gagnants et secteurs)'):
        buf=io.BytesIO()
        with pd.ExcelWriter(buf,engine='openpyxl') as w:
            for name,d in [('Gagnants',winners),('Secteurs',summary),('Couverture',cov),('Diagnostic_filtre',diag)]: d.to_excel(w,sheet_name=name,index=False)
        st.session_state['export_v45']=buf.getvalue()
    if 'export_v45' in st.session_state:
        st.download_button('Télécharger Excel',st.session_state['export_v45'],'momentum_v4_5.xlsx')
