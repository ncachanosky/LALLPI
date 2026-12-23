"""Build the v2 speech catalog and draw the annual sample.

WORK IN PROGRESS. Not released.

Input   popin.duckdb, from https://github.com/andrepyles/POPIN/releases/tag/v4.1.0
        data/2027/presidents.csv  (terms of office)
        data/2027/annual_addresses.csv  (addresses collected by hand or from Arnold, Doyle and Wiesehomeier)
Output  data/2027/speech_catalog.csv   every POPIN speech, with status and reason
        raw/speeches/annual_sample/    text of each sampled speech (not in git)

Usage   python code/2027/01_build_speech_catalog.py path/to/popin.duckdb [--no-texts]

Rules
-----
* The president is assigned from the DATE of the speech and presidents.csv, not from
  POPIN's label: POPIN gives a whole transition year to one president (e.g. Argentina
  2015 is all "Macri", though Fernandez de Kirchner governed until 10 December).
* Excluded: multilateral and foreign events, speeches by others, texts under MIN_WORDS,
  repeated texts, and undated texts in a transition year.
* Up to N_MAX eligible speeches per country-year, for the president with most days in
  office that year. The draw rotates over quarters and uses a fixed hash, so it can be
  reproduced and nobody picks the speeches.
Occasion and audience are keyword rules on the title, link and opening words. They are
approximate, above all for YouTube transcripts, which have no title.
"""
import argparse
import hashlib
import re
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "2027"
N_MAX, N_FLAG, MIN_WORDS, SEED = 10, 5, 300, "lallpi-2027"
YEARS = range(2000, 2026)

MONTHS = {m: i + 1 for i, m in enumerate(
    "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split())}
MONTHS |= {"setiembre": 9, "janeiro": 1, "fevereiro": 2, "marco": 3, "maio": 5, "junho": 6,
           "julho": 7, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}
MONTHS |= {k: v for k, v in zip("ene feb mar abr may jun jul ago sep oct nov dic".split(), range(1, 13))}
_M = "|".join(sorted(MONTHS, key=len, reverse=True))


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s)


def find_date(text, year):
    """First full date in `text` that falls in `year`; None if there is none."""
    found = []
    for m in re.finditer(r"(?<!\d)(20\d\d)[-./_ ](\d{1,2})[-./_ ](\d{1,2})(?!\d)", text):
        found.append((m.start(), m[1], m[2], m[3]))
    for m in re.finditer(r"(?<!\d)(\d{1,2})[-./_ ](\d{1,2})[-./_ ](20\d\d)(?!\d)", text):
        found.append((m.start(), m[3], m[2], m[1]))
    for m in re.finditer(rf"(?<!\d)(\d{{1,2}})[oa]?[ \-_]*(?:de[ \-_]+)?({_M})[ \-_,]*(?:de[l]?[ \-_]+)?(20\d\d)", text):
        found.append((m.start(), m[3], MONTHS[m[2]], m[1]))
    for m in re.finditer(rf"\b({_M})[ \-_]+(\d{{1,2}})[ ,\-_/]*(?:de[l]?[ \-_]+)?(20\d\d)", text):
        found.append((m.start(), m[3], MONTHS[m[1]], m[2]))
    for _, y, mo, d in sorted(found, key=lambda t: t[0]):
        try:
            out = date(int(y), int(mo), int(d))
        except ValueError:
            continue
        if out.year == year:
            return out
    return None


FOREIGN_HOST = re.compile(r"(^|//|\.)(un\.org|un\.int|oas\.org|summit-americas\.org|ilo\.org|comunidadandina\.org|clad\.org)|gadebate|digitallibrary\.un")
FOREIGN = re.compile(
    r"asamblea general de (la|las) (onu|naciones|organizacion)|asamblea general (escuchara|andalena)|presidente de la asamblea general"
    r"|assembleia[- ]geral|naciones[- ]unidas|nacoes[- ]unidas|\bonu\b|consejo de seguridad"
    r"|\bcumbre|\bcupula\b|\bg-?20\b|\bg-?77\b|\bmercosu[rl]\b|\bcelac\b|\bunasu[rl]\b|\bsica\b|\bbrics\b|\boea\b|organizacion de (los )?estados americanos"
    r"|iberoamerican|foro economico mundial|\bdavos\b|\bcop ?-?\d\d\b|visita (de estado|oficial)|declara[cs][ai]?[oc]?[ao]?[on]? (conjunta|a imprensa por ocasiao da visita)"
    r"|declaracion conjunta|presidente pro tempore|gabinete binacional|apos (a )?reuniao.{0,20} com o president|(con|al|del|do|com o|ao) (presidente|primer ministro|primeiro ministro|canciller|chanceler|rey) (de|da|do|del) (?!la republica|la nacion|a republica|republica|senado|banco|brasil)"
    r"|\b(en|em|de|parlamento) (la |a )?(ciudad de |cidade de )?(casa blanca|washington|nueva york|new york|nova york|miami|madrid|roma|italia|paris|francia|londres|berlin|alemania|moscu|rusia|pekin|beijing|china|tokio|japon|nueva delhi|calcuta|ginebra|bruselas|la habana|cuba|guyan\w*|iran|teheran|portugal|lisboa|america latina|america del sur)\b")
FOREIGN_TEXT = re.compile(
    r"asamblea general de (la|las) (onu|naciones|organizacion)|asamblea general (escuchara|andalena)|presidente de la asamblea general"
    r"|assembleia geral da|cumbre (de|iberoamericana|mundial|extraordinaria|global)|\bcupula (de|do|mundial)|visita (de estado|oficial)|declaracion conjunta|consejo de seguridad de")
# A press note that reports a speech in the third person is not a speech.
NEWS = re.compile(r"(el|la) (dr\.? |doctor |senor[a]? )?(primer mandatario|mandatari[oa]|president[ea]|jefe de estado|batlle|vazquez|mujica)[^.]{0,140}?\b(dijo|senalo|afirmo|destaco|sostuvo|aseguro|anuncio|expreso|agrego|manifesto|resalto|indico|recordo|explico|subrayo|reitero|inauguro|participo|encabezo|recibio)\b")
OTHER_SPEAKER = re.compile(
    r"(conferencia[- ]de[- ]prensa|palabras|discurso|declaraciones|intervencion|mensaje|exposicion)[- ](de(l|[- ]la)?|de[- ]los)[- ]"
    r"(sr\.?[- ]|senor[a]?[- ])?(jefe[- ]de[- ]gabinete|ministr[oa]s?|secretari[oa]|vice[- ]?president[ea]|canciller|primera[- ]dama|vocero|gobernador|intendente)")

TYPES = [  # first match wins
    ("annual address", r"sesiones ordinarias|cuenta publica|21 ?de ?mayo|mensaje (presidencial|a la nacion ante)|(informe|mensaje) (de |a la nacion|a la asamblea|al congreso|anual)|memoria y cuenta|rendi(r|cion)( de)? cuentas?|informe-a-la-nacion|\b\w+ informe de gobierno|mensaje al congreso|honorable (congreso|asamblea)|honorables? (diputad|congresist)"),
    ("inauguration of president", r"toma de posesion|transmision (del? )?mando|investidura|discurso de posse|asuncion presidencial|juramentacion (como|del) president"),
    ("campaign or party event", r"campan[a] (electoral|admirable)|\bcandidat|\bmitin\b|cierre de campana|concentracion|\bcomicio|consejo general del partido|convencion (nacional )?del partido|\bfsln\b|\bpsuv\b|marcha (bolivariana|popular|antiimperialista)|frente sandinista"),
    ("weekly program or press conference", r"alo,? presidente|enlace ciudadano|en contacto con maduro|conferencia de prensa|rueda de prensa|coletiva|consejo comun(al|itario)|consejo comunal|lunes con maduro|entrevista|briefing|conferencia matutina|cafe com o presidente"),
    ("address to the nation", r"cadena nacional|mensaje a la nacion|pronunciamento a nacao|em cadeia|rede nacional|mensaje al pais|transmision conjunta|discurso a la nacion"),
    ("military or police", r"fuerza[s]? armada|fuerza aerea|\bejercito\b|\barmada\b|guardia nacional|carabinero|policia|\bmilitar|marinha|oficiales|oficiais"),
    ("commemoration", r"aniversario|conmemora|comemora|homenaje|homenagem|independencia|bicentenario|natalicio|dia (nacional|internacional|de la|del|mundial)"),
    ("opening or public works", r"inaugura|entrega|primera piedra|lancamento|lanzamiento|obras|visita[- ](a|inspectiva)|puesta en marcha|firma|promulga|sancion|assinatura|anuncia"),
    ("meeting or ceremony", r"encuentro|reunion|reuniao|foro|congreso|conferencia|seminario|graduacion|formatura|ceremonia|cerimonia|\bacto\b|condecoracion|encontro|cena|almuerzo"),
]
TYPES = [(n, re.compile(p)) for n, p in TYPES]


HEADING = re.compile(
    r"(?i:\b(palabras|discurso|mensaje|intervenci[oó]n|declaraci[oó]n|cadena nacional|conferencia de prensa|pronunciamento|consejo comun\w+)\b)"
    r"|S\.E\. |\b[A-ZÁÉÍÓÚÑ]{4,}(?: [A-ZÁÉÍÓÚÑ0-9“”\",#-]+){3,}")
GREETING = re.compile(
    r"(?<=[a-záéíóú”\"])\.(?=[A-ZÁÉÍÓÚ¡])|\s(Muchas gracias|Gracias|Muy buen[ao]s|Buen[ao]s|Señor[a]? president|Señores|Compatriotas|Amigas|Queridos)\b")


def title_of(url, head):
    """Readable title from the link, else from the first line of the text."""
    slug = unquote(url).rstrip("/").split("/")[-1]
    if "@@download" in url:
        slug = unquote(url).split("/@@download")[0].split("/")[-1]
    slug = re.sub(r"\.(pdf|docx?|html?|asp|php).*$|\?.*$", "", slug, flags=re.I)
    slug = re.sub(r"^\d{4,6}-", "", slug)
    slug = re.sub(r"^blank-?\d*$", "", slug)
    words = re.sub(r"[-_.+]+", " ", slug).strip()
    if len(re.findall(r"[A-Za-zÀ-ÿ]{3,}", words)) >= 3 and "youtu" not in url:
        return words[:160]
    if "youtu" in url:
        return ""
    first = re.sub(r"\s+", " ", head).strip()
    first = re.sub(r"^.{0,40}SECR?ETAR[IÍ]A DE COMUNICACIONES.{0,60}?Centro Am[eé]rica[ .\-]*\d*\s*", "", first)
    m = HEADING.search(first[:450])
    if not m:
        return ""
    t = first[m.start():]
    cut = GREETING.search(t, 25)
    return (t[: cut.start()] if cut else t)[:160].strip(" .-|")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("--no-texts", action="store_true")
    ap.add_argument("--texts-dir", default=str(DATA / "raw" / "speeches" / "annual_sample"))
    a = ap.parse_args()

    P = pd.read_csv(DATA / "presidents.csv", parse_dates=["START", "END"])
    P["END"] = P["END"].fillna(pd.Timestamp("2100-01-01"))
    terms = {i: list(g.itertuples()) for i, g in P.groupby("ISO3")}

    def in_office(iso, d):
        d = pd.Timestamp(d)
        return next((t for t in terms[iso] if t.START <= d < t.END), None)

    def main_president(iso, y):
        lo, hi = pd.Timestamp(y, 1, 1), pd.Timestamp(y + 1, 1, 1)
        days = {}
        for t in terms[iso]:
            n = (min(hi, t.END) - max(lo, t.START)).days
            if n > 0:
                days[(t.PRESIDENT, t.SURNAME)] = days.get((t.PRESIDENT, t.SURNAME), 0) + n
        return max(days, key=days.get), len(days)

    MAIN = {(i, y): main_president(i, y) for i in terms for y in YEARS}

    con = duckdb.connect(a.db, read_only=True)
    con.execute("set memory_limit='1500MB'; set threads=2")
    rows = con.execute("""
        select id, iso3, leader_name, discourse_place, discourse_date, discourse_year, source, word_count,
               substr(discourse, 1, 700) head, md5(lower(substr(discourse, 200, 600))) h
        from discourses where dtype = 'SPEECH' and iso3 <> 'CUB' order by id""").fetchall()

    out, seen = [], set()
    for id_, iso, label, place, d, y, url, words, head, h in rows:
        yt = "youtu" in url.lower()
        title = title_of(url, head)
        nt, nh = norm(title), norm(unquote(url) if not yt else "") + " | " + norm(head)
        # date
        precision = "day"
        if d.strftime("%m-%d") == "01-01" or d.year != y:
            better = find_date(nh, y)
            d, precision = (better, "day (from text or link)") if better else (None, "year")
        # president
        (pres, sur), n_pres = MAIN[(iso, y)]
        who = in_office(iso, d) if d else None
        same_label = norm(label).split()
        if d:
            president = who.PRESIDENT if who else ""
        elif n_pres == 1:
            president = pres
        else:
            hit = [t for t in terms[iso] if all(w in " ".join(same_label) for w in norm(t.SURNAME.replace("-", " ")).split()[:1])
                   and t.START.year <= y <= t.END.year]
            president = hit[0].PRESIDENT if hit else ""
        # occasion and audience
        scope = nt + " | " + nh[-(len(norm(head))):][:350]
        kind = next((n for n, rx in TYPES if rx.search(nt.replace("-", " "))), None) or \
               next((n for n, rx in TYPES[:5] if rx.search(scope)), None) or ("other" if title else "not identified")
        foreign = bool(FOREIGN_HOST.search(url.lower()) or FOREIGN.search(nt) or FOREIGN_TEXT.search(norm(head)[:350])) and kind != "annual address"
        if FOREIGN_HOST.search(url.lower()):
            foreign = True
        other = bool(OTHER_SPEAKER.search(nt.replace(" ", "-")) or OTHER_SPEAKER.search(norm(head)[:250]))
        news = not yt and bool(NEWS.search(norm(head)[:450])) and "presidencia.gub.uy" in url and not re.search(r"palabras (de|pron)|discurso", norm(head)[:250])
        check = "president named in title or opening" if president and any(
            w in nt + norm(head) for w in [norm(who.SURNAME.replace("-", " ")) if who else norm(president)]) else \
            ("official speech page" if not yt and re.search(r"gob\.|gov\.|presidencia", url) else "not verified")
        names = {t.PRESIDENT: norm(t.PRESIDENT).replace(" de kirchner", "") for t in terms[iso]}
        wrong = bool(president) and names[president] not in nt and any(
            v in nt for k, v in names.items() if k != president)
        # status
        if words < MIN_WORDS: why = f"under {MIN_WORDS} words"
        elif other: why = "speaker is not the president"
        elif news: why = "press note, not a speech text"
        elif wrong: why = "title names another president (date may be wrong)"
        elif foreign: why = "international or foreign audience"
        elif h in seen: why = "repeated text"
        elif not president: why = "date or president unclear"
        elif president != pres: why = "not the main president of the year"
        else: why = ""
        seen.add(h)
        out.append(dict(
            SPEECH_ID=f"{iso}_{y}_{id_[:8]}", COLLECTION="POPIN v4.1.0", ISO3=iso, YEAR=y, PRESIDENT=president,
            DATE=d.isoformat() if d else "", DATE_PRECISION=precision, OCCASION=title, OCCASION_TYPE=kind,
            PLACE=(place or "").strip(), AUDIENCE="international" if foreign else "domestic",
            SOURCE_TYPE="youtube transcript" if yt else "written text", SPEAKER_CHECK=check, WORDS=words, SOURCE_URL=url,
            STATUS="excluded" if why else "eligible", REASON=why, POPIN_ID=id_, FILE="", _q=(d.month - 1) // 3 if d else 9,
            _r=hashlib.md5((SEED + id_).encode()).hexdigest(), SUR=sur))
    C = pd.DataFrame(out)

    # draw: rotate over quarters, random order inside each quarter
    E = C[C.STATUS == "eligible"].sort_values("_r").copy()
    E["_k"] = E.groupby(["ISO3", "YEAR", "_q"]).cumcount()
    E = E.sort_values(["ISO3", "YEAR", "_k", "_r"])
    pick = E.groupby(["ISO3", "YEAR"]).head(N_MAX).index
    C.loc[pick, "STATUS"] = "sampled"
    C.loc[C.STATUS == "eligible", "STATUS"] = "reserve"
    s = C.STATUS == "sampled"
    C.loc[s, "FILE"] = ["speeches/annual_sample/%s/%s_%s_%s_%s.txt" % (r.ISO3, r.ISO3, r.DATE or r.YEAR, r.SUR, r.POPIN_ID[:8])
                        for r in C[s].itertuples()]
    C = C.sort_values(["ISO3", "YEAR", "DATE", "SPEECH_ID"])
    A = pd.read_csv(DATA / "annual_addresses.csv", dtype=str, encoding="utf-8-sig").assign(STATUS="annual address")
    A["OCCASION_TYPE"], A["AUDIENCE"], A["SOURCE_TYPE"] = "annual address", "domestic", "written text"
    out = pd.concat([A, C.drop(columns=["_q", "_r", "SUR"]).astype(str)])[[c for c in C.columns if c not in ("_q", "_r", "SUR")]]
    out.sort_values(["ISO3", "YEAR", "DATE", "SPEECH_ID"], na_position="first").to_csv(DATA / "speech_catalog.csv", index=False, encoding="utf-8-sig")

    if not a.no_texts:
        base = Path(a.texts_dir)
        for r in C[C.STATUS == "sampled"].itertuples():
            f = base / Path(r.FILE).relative_to("speeches/annual_sample")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(con.execute("select discourse from discourses where id = ?", [r.POPIN_ID]).fetchone()[0], encoding="utf-8")
    print(C.STATUS.value_counts().to_string())
    print(C.REASON[C.REASON != ""].value_counts().to_string())


if __name__ == "__main__":
    main()
