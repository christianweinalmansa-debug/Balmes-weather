"""Collect dated public references for BW. All displayed times are Europe/Paris."""
import json, re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.request import Request, urlopen
from bs4 import BeautifulSoup

zone = ZoneInfo("Europe/Paris")
now = datetime.now(zone)
path = Path("megeve.json")
data = json.loads(path.read_text()) if path.exists() else {}
months = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
def clean(el):
    return " ".join(el.get_text(" ", strip=True).split()).replace("−","-")

def temperature(s):
    m = re.search(r"(?<![\d.,])([+-]?\s*\d{1,2}(?:[.,]\d+)?)\s*°\s*C",s)
    if m:
        v = float(m[1].replace(" ","").replace(",","."))
        if -50 <= v <= 50:
            return v

def read(url):
    with urlopen(Request(url, headers={"User-Agent":"BalmesWeather/1.0 (+https://github.com/christianweinalmansa-debug/Balmes-weather)"}),timeout=18) as response:
        return BeautifulSoup(response.read(), "html.parser")

def save(name,dt,t):
    age = now.timestamp()-dt.timestamp()
    if t is not None and 0 <= age < 7200:
        data[name] = dict(time=int(dt.timestamp()),t=t)
        print(name,dt,t)
        return True

def station(code,slug):
    soup = read(f"https://www.meteociel.fr/temps-reel/obs_villes.php?code2={code}")
    page = clean(soup)
    place, height = ("Combloux","1183") if code=="74083002" else ("Meg[eè]ve","1080")
    match = re.search(rf"{place}\s*\(74\)\s*\(\s*{height}\s*m\s*\)",page,re.I)
    if not match:
        print(code,clean(soup.title) if soup.title else "No title")
        raise ValueError("Missing station identity")
    header=page[match.end():match.end()+140]
    print(code,header)
    for tr in soup.select("tr"):
        cols=tr.find_all("td",recursive=False)
        if len(cols)<3 or cols[0].find("table"): continue
        cells=[clean(c) for c in cols[:6]]
        hour = re.fullmatch(r"(\d{1,2})\s*[h:]\s*(?:00)?",cells[0])
        if not hour: continue
        print(code,cells)
        for day in [now,now-timedelta(days=1)]:
            if not re.search(rf"\b0?{day.day}(?:er)?\s+{months[day.month-1]}\s+{day.year}",header,re.I): continue
            dt=day.replace(hour=int(hour[1]),minute=0,second=0,microsecond=0)
            if save(code,dt,temperature(" ".join(cells[1:3]))): return
        break
    pos=page.rfind("Humidex")
    print(code,"No current observation",page[pos:pos+330])

def bulletin():
    page = clean(read("https://www.megeve-tourisme.fr/informations-pratiques/infos-live/"))
    section = page.split("Dernière mise à jour",1)[-1].split("Ski alpin",1)[0][:650]
    print("Tourisme",section[:425])
    m = re.search(r"(\d\d/\d\d/\d{4}).{0,12}?(\d\d:\d\d)",section)
    if m and "Température" in section:
        dt = datetime.strptime(m[1]+" "+m[2],"%d/%m/%Y %H:%M").replace(tzinfo=zone)
        save("tourisme",dt,temperature(section.split("Température",1)[1][:20]))

for name,fn in [("Combloux",lambda:station("74083002","combloux")),("Megève",lambda:station("74173001","megeve")),("Tourisme",bulletin)]:
    try: fn()
    except Exception as e: print("::warning::",name,str(e))
if data: path.write_text(json.dumps(data,sort_keys=True)+"\n")
