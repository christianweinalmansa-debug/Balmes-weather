import os,json,urllib.request,urllib.parse,datetime as dt,statistics as st
from zoneinfo import ZoneInfo
from pathlib import Path
UTC=dt.timezone.utc
now=dt.datetime.now(UTC)
def get(url,p):
    with urllib.request.urlopen(url+'?'+urllib.parse.urlencode(p),timeout=25) as r: return json.load(r)
def ec(path,**p):
    j=get('https://api.ecowitt.net/api/v3/'+path,dict(application_key=os.environ['ECOWITT_APPLICATION_KEY'],api_key=os.environ['ECOWITT_API_KEY'],**p))
    if int(j['code'])!=0: raise ValueError('Ecowitt rejected request')
    return j['data']
specs=[('ecmwf_ifs',0),('gfs_seamless',0),('icon_seamless',0),('meteofrance_arome_france_hd',1),('ukmo_global_deterministic_10km',0),('dmi_harmonie_arome_europe',1),('meteofrance_arpege_europe',1),('ecmwf_aifs025_single',0)]
def forecast(model,lat,lon):
    endpoint='ecmwf' if model.startswith('ecmwf') else 'forecast'
    return get('https://api.open-meteo.com/v1/'+endpoint,dict(latitude=lat,longitude=lon,models=model,hourly='temperature_2m,wind_speed_10m,cloud_cover',forecast_days=2,timezone='GMT'))['hourly']
def observed_sky():
    reports={}
    try:
        data=get('https://aviationweather.gov/api/data/metar',dict(ids='LEBL,LESU',format='json',hours=2))
        for m in data:
            station=m.get('icaoId')
            stamp=m.get('obsTime')
            if not isinstance(stamp,(int,float)) or not 0<=now.timestamp()-stamp<=5400: continue
            raw=m.get('rawOb','')
            covers=[c.get('cover') for c in m.get('clouds',[]) if isinstance(c,dict)]
            rank={'SKC':0,'CLR':0,'NSC':0,'NCD':0,'FEW':20,'SCT':45,'BKN':75,'OVC':100,'VV':100}
            values=[rank[c] for c in covers if c in rank]
            if 'CAVOK' in raw.split(): values.append(0)
            if not values: continue
            if station not in reports or stamp>reports[station]['timestamp']:
                reports[station]={'station':station,'timestamp':stamp,'cloud':max(values),'raw':raw}
    except Exception: pass
    return reports
def run():
    path=Path('calibration.json')
    state=json.loads(path.read_text()) if path.exists() else {}
    state['observed_sky']=observed_sky()
    devices=ec('device/list',page=1,limit=50)
    devices=devices if isinstance(devices,list) else devices['list']
    for key,name,lat,lon in [('bcn','Casa Balmes',41.40,2.15),('alp','Alp',42.37,1.89)]:
        matches=[d for d in devices if d.get('name')==name]
        if len(matches)!=1: raise ValueError('Station mapping failed: '+key)
        a=state.setdefault(key,{'pending':{},'errors':{},'bias':{}})
        pending=a['pending']; errors=a['errors']
        individual=a.setdefault('model_pending',{}); scores=a.setdefault('model_errors',{})
        zone=ZoneInfo('Europe/Madrid')
        start=(now-dt.timedelta(days=3)).astimezone(zone).strftime('%Y-%m-%d %H:%M:%S')
        end=now.astimezone(zone).strftime('%Y-%m-%d %H:%M:%S')
        hist=ec('device/history',mac=matches[0]['mac'],start_date=start,end_date=end,cycle_type='5min',call_back='outdoor',temp_unitid=1)
        samples={}
        for stamp,value in hist['outdoor']['temperature']['list'].items():
            try:
                when=dt.datetime.fromtimestamp(int(stamp),UTC)
                val=float(value)
                if not -60<val<60: continue
                hour=when.replace(minute=0,second=0,microsecond=0)
                if when.minute>=30: hour+=dt.timedelta(hours=1)
                distance=abs((when-hour).total_seconds())
                if distance<=600 and hour<=now and (hour not in samples or distance<samples[hour][0]): samples[hour]=(distance,val)
            except (ValueError,TypeError,OverflowError): continue
        for hour,(_,val) in samples.items():
            k=hour.isoformat()
            if k in pending and k not in errors:
                p=pending[k]; errors[k]=[p[1],round(val-p[0],2)]
            for model,pred in individual.get(k,{}).items():
                scores.setdefault(model,{}).setdefault(k,[pred[1],round(val-pred[0],2)])
        a['last_verification']=now.isoformat()
        a['observations_available']=len(samples)
        if not a.get('model_issued') or now.timestamp()-a['model_issued']>=3*3600:
            models=[]
            diagnostics={}
            for model,regional in specs:
                try:
                    h=forecast(model,lat,lon)
                    if sum(isinstance(v,(int,float)) for v in h.get('temperature_2m',[]))<24: raise ValueError('Insufficient coverage')
                except Exception:
                    fallback={'dmi_harmonie_arome_europe':'knmi_harmonie_arome_europe','ecmwf_ifs':'ecmwf_ifs025','meteofrance_arome_france_hd':'meteofrance_arome_france'}.get(model)
                    if not fallback:
                        diagnostics[model]='unavailable'; continue
                    try: h=forecast(fallback,lat,lon)
                    except Exception:
                        diagnostics[model]='unavailable'; continue
                    model=fallback
                diagnostics[model]='received'
                models.append((model,regional,{t:[h[f][i] for f in ('temperature_2m','wind_speed_10m','cloud_cover')] for i,t in enumerate(h['time'])}))
            a['model_sources']=diagnostics
            if len(models)>=3:
                for t in sorted(set().union(*(m.keys() for _,_,m in models))):
                    when=dt.datetime.fromisoformat(t).replace(tzinfo=UTC); lead=(when-now).total_seconds()/3600
                    if not 6<=lead<=30: continue
                    vals=[[],[],[]]
                    for model,regional,m in models:
                        if t not in m: continue
                        for i,v in enumerate(m[t]):
                            if isinstance(v,(float,int)): vals[i]+=[v]*(4 if key=='alp' and i==0 and regional else (3 if lead<24 else 1) if regional else 2)
                    if not all(vals): continue
                    temp,wind,cloud=map(st.median,vals)
                    local=when.astimezone(ZoneInfo('Europe/Madrid')).hour
                    night=local<8 or local>=22
                    bucket='inversion' if key=='alp' and night and wind<8 and cloud<35 else 'night' if night else 'day'
                    pending.setdefault(when.isoformat(),[round(temp,2),bucket])
                    for model,regional,m in models:
                        if t in m and isinstance(m[t][0],(int,float)):
                            individual.setdefault(when.isoformat(),{}).setdefault(model,[m[t][0],bucket])
                if individual:
                    a['model_issued']=now.timestamp()
                    a['issued']=now.timestamp()
        a['pending']={k:v for k,v in pending.items() if dt.datetime.fromisoformat(k)>now-dt.timedelta(days=3)}
        a['errors']={k:v for k,v in errors.items() if dt.datetime.fromisoformat(k)>now-dt.timedelta(days=90)}
        a['model_pending']={k:v for k,v in individual.items() if dt.datetime.fromisoformat(k)>now-dt.timedelta(days=3)}
        a['model_errors']={m:{k:v for k,v in e.items() if dt.datetime.fromisoformat(k)>now-dt.timedelta(days=90)} for m,e in scores.items()}
        a['model_skill']={}
        for model,e in a['model_errors'].items():
            a['model_skill'][model]={}
            for b in ('day','night','inversion'):
                rows=[(k,v[1]) for k,v in e.items() if v[0]==b]
                if rows:
                    a['model_skill'][model][b]={'samples':len(rows),'days':len({k[:10] for k,v in rows}),'mae':round(st.mean(abs(v) for k,v in rows),2),'bias':round(st.mean(v for k,v in rows),2)}
        a['bias']={}
        for b in ('day','night','inversion'):
            samples=[(k,v[1]) for k,v in a['errors'].items() if v[0]==b]
            days=len({k[:10] for k,v in samples})
            a['bias'][b]={'days':days,'samples':len(samples),'correction':round(max(-5,min(5,st.median(v for k,v in samples)))*min(1,days/30),2) if days>=10 and len(samples)>=30 else 0}
    path.write_text(json.dumps(state,separators=(',',':')))
try: run()
except Exception as exc: raise SystemExit('Calibration failed: '+type(exc).__name__+'; check station mapping, history response or provider availability')
