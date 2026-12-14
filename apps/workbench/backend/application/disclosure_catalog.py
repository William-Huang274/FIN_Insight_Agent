"""Read-only financial index of a verified public release. Never stores project data."""

from array import array
from collections import OrderedDict
from contextlib import closing
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode, urlsplit
import json, re, sqlite3, zlib, os, tempfile, shutil, threading
from sec_agent.research_foundation.financial_accounts import account_path, LABELS
from sec_agent.research_foundation.research_library import open_library

VERSION = "2"
NAMES = dict(
    OperatingIncomeLoss="营业利润",
    NetIncomeLoss="净利润",
    Assets="资产总额",
    Liabilities="负债合计",
    Revenues="营业收入",
    RevenueFromContractWithCustomerExcludingAssessedTax="营业收入（扣除代收税款）",
    NetCashProvidedByUsedInOperatingActivities="经营活动现金净流量",
    PaymentsToAcquirePropertyPlantAndEquipment="现金购建支出",
    CashAndCashEquivalentsAtCarryingValue="现金及现金等价物",
    AccountsPayableCurrent="应付账款",
    GrossProfit="毛利润",
    EarningsPerShareDiluted="稀释每股收益",
    StockholdersEquity="股东权益",
    ResearchAndDevelopmentExpense="研发费用",
)


def js(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def key(*parts):
    return sha256(js(parts).encode()).hexdigest()


def norm(x):
    try:
        n = Decimal(str(x))
        return (
            format(n, "f").rstrip("0").rstrip(".")
            if n.as_tuple().exponent < 0
            else str(n)
        )
    except (InvalidOperation, TypeError):
        return str(x)


def readonly(path):
    db = sqlite3.connect(
        Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True
    )
    db.row_factory = sqlite3.Row
    db.execute("pragma mmap_size=268435456")
    return db


def public_url(s):
    try:
        u = urlsplit(s or "")
        return (
            s
            if u.scheme == "https" and u.hostname and not u.username and not u.password
            else ""
        )
    except ValueError:
        return ""


def original(sid, passage=""):
    return "/workspace/assets?" + urlencode(
        dict(view="library", original="1", doc=sid, passage=passage)
    )


def match(cik, tag, start, end, unit):
    return key(str(cik or "").lstrip("0"), tag, start or "", end or "", unit)


def blocks(text):
    # Only delimited tables with a header rule. Retain the entire block including footnotes.
    lines = text.splitlines()
    i = 1
    while i < len(lines):
        if (
            lines[i - 1].count("|") >= 2
            and lines[i].count("|") >= 2
            and re.fullmatch(r"[\s:|\-]+", lines[i])
            and "-" in lines[i]
        ):
            start = i - 1
            i += 1
            while i < len(lines) and "|" in lines[i]:
                i += 1
            if i > start + 2:
                table = "\n".join(lines[start:i])
                if re.search(r"\d", table):
                    context = next(
                        (
                            s.strip(" #*")
                            for s in reversed(lines[max(0, start - 5) : start])
                            if s.strip() and "|" not in s
                        ),
                        "",
                    )
                    yield context[-140:], table
        else:
            i += 1


def usable(s):
    if s["access_state"] != "readable":
        return False
    if s["vintage"] in ("known_as_of", "current_revised"):
        return bool(json.loads(s["metadata"] or "{}").get("known_at"))
    return True


def build(source, target, release, physical=None):
    with closing(readonly(source)) as db, closing(sqlite3.connect(target)) as out:
        out.executescript("""
  pragma journal_mode=off;pragma synchronous=off;pragma temp_store=file;
  create table meta(release,version);
  create table observations(k text,observed text,value text,origin text,body blob);
  create table cards(k text primary key,kind text,issuer text,sector text,fy text,fp text,ending text,form text,account text,topic text,lookup text,words text,summary text);
  create virtual table terms using fts5(body,content='',tokenize='unicode61');
  create table dates(k text,day text);
  """)
        out.execute("insert into meta values(?,?)", (release, VERSION))
        src = {
            s["id"]: s
            for s in db.execute(
                "select id,title,digest,url,published_at,access_state,vintage,metadata from sources"
            )
            if usable(s)
        }
        companies = {
            r["entity_id"]: (
                r["ticker"] or "",
                json.loads(r["payload"]).get("name") or r["entity_id"],
                r["sector"] or "",
                str(json.loads(r["payload"]).get("cik") or ""),
            )
            for r in db.execute("select * from company_cards")
        }
        filings = {
            (r["entity_id"], r["accession"]): r
            for r in db.execute("select * from filing_catalog")
            if r["source_id"] in src
        }
        bysource = {r["source_id"]: r for r in filings.values()}
        owners = {}
        for e, s in db.execute("select entity_id,source_id from entity_sources"):
            owners.setdefault(s, set()).add(e)

        def insert(
            k,
            kind,
            e,
            title,
            value,
            unit,
            start,
            end,
            fy,
            fp,
            form,
            account,
            day,
            rid,
            extra,
            lookup="",
            terms="",
            topic="",
        ):
            ticker, name, sector, _ = companies.get(e, ("", e or "未标明主体", "", ""))
            issuer = " · ".join(dict.fromkeys(x for x in (ticker, name) if x))
            row = dict(
                key=k,
                kind=kind,
                issuer=issuer,
                title=title,
                value=str(value or "0"),
                unit=unit or "",
                start=start or "",
                end=end or "",
                fy=str(fy or ""),
                fp=fp or "",
                form=form or "",
                account=account or "",
                day=day or "",
                sector=sector,
                topic=topic,
            )
            if value is None:
                row["value"] = ""
            out.execute(
                "insert into observations values(?,?,?,?,?)",
                (
                    k,
                    day or "",
                    norm(value),
                    rid,
                    zlib.compress(js(dict(row, **extra)).encode(), 2),
                ),
            )
            out.execute("insert into dates values(?,?)", (k, day or ""))
            words = " ".join(
                [
                    issuer,
                    title,
                    topic,
                    account or "",
                    extra.get("tag", ""),
                    extra.get("scope", ""),
                    sector,
                ]
            ).lower()
            old = out.execute(
                "select rowid,summary from cards where k=?", (k,)
            ).fetchone()
            if old:
                prev = json.loads(old[1])
                if prev["day"] > row["day"]:
                    return
                if not row["fy"] and prev["fy"]:
                    row.update(fy=prev["fy"], fp=prev["fp"])
                out.execute(
                    "update cards set fy=?,fp=?,form=?,summary=? where k=?",
                    (row["fy"], row["fp"], row["form"], js(row), k),
                )
            else:
                n = out.execute(
                    "insert into cards values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        k,
                        kind,
                        issuer,
                        sector,
                        row["fy"],
                        row["fp"],
                        end or "",
                        form or "",
                        account or "",
                        topic,
                        lookup,
                        words,
                        js(row),
                    ),
                ).lastrowid
                if terms:
                    out.execute("insert into terms(rowid,body) values(?,?)", (n, terms))

        valid = set()
        for r in db.execute(
            "select f.*,p.fiscal_year as fy,p.period as fp,p.basis from financial_points f left join financial_periods p on p.fact_id=f.id order by f.filed_at,f.id"
        ):
            sid = r["source_id"]
            if sid not in src:
                continue
            valid.add(r["id"])
            s = src[sid]
            e = r["entity_id"]
            f = filings.get((e, r["accession"]))
            tag = r["taxonomy"] + ":" + r["concept"]
            p = json.loads(r["payload"])
            start, end = r["period_start"], r["period_end"]
            cik = companies.get(e, ("",) * 4)[3]
            sec = (urlsplit(s["url"] or "").hostname or "") in (
                "www.sec.gov",
                "data.sec.gov",
                "sec.gov",
            ) and bool(re.fullmatch(r"\d{10}-\d\d-\d{6}", r["accession"] or ""))
            kind = (
                "sec"
                if sec
                else "external" if r["taxonomy"].startswith("FinMind:") else "reported"
            )
            fy = (
                None
                if r["basis"]
                in (
                    "provider_observation_calendar_year_period_unverified",
                    "reviewed_period_end_year_not_issuer_fy_label",
                    "unresolved",
                )
                else r["fy"]
            )
            scope = {
                k: p[k]
                for k in (
                    "dimensions",
                    "segment",
                    "business_scope",
                    "statement",
                    "consolidated",
                    "context_dimensions",
                )
                if p.get(k)
            }
            k = key("fact", e, tag, r["unit"], start, end, scope)
            path = account_path(r["taxonomy"], r["concept"])
            title = NAMES.get(r["concept"]) or r["label"] or r["concept"]
            url = public_url(f["url"] if f else s["url"])
            if sec and not f and cik.isdigit():
                acc = r["accession"]
                url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{acc}-index.htm"
            extra = dict(
                tag=tag,
                url=url,
                document=(f["form"] if f else r["form"]) or s["title"],
                quote=p.get("evidence_row") or "",
                scope=" · ".join(map(str, scope.values())),
                basis=r["basis"],
                accession=r["accession"],
            )
            insert(
                k,
                kind,
                e,
                title,
                r["value"],
                r["unit"],
                start,
                end,
                fy,
                r["fp"],
                r["form"],
                LABELS.get(path.split("/")[0], "其他科目"),
                r["filed_at"],
                r["id"],
                extra,
                (
                    match(cik, tag, start, end, r["unit"])
                    if sec and cik and not scope
                    else ""
                ),
                topic=title,
            )
        for r in db.execute("select * from industry_metric_observations"):
            if r["source_id"] not in src:
                continue
            p = json.loads(r["payload"])
            s = src[r["source_id"]]
            scope = r["business_scope"] or ""
            k = key(
                "industry",
                r["entity_id"],
                r["metric"],
                scope,
                r["unit"],
                r["period_start"],
                r["period_end"],
                r["observation_date"],
                r["value_state"],
                r["comparator"],
                p.get("qualifiers"),
            )
            insert(
                k,
                "industry",
                r["entity_id"],
                p.get("label") or r["metric"],
                r["value"],
                r["unit"],
                r["period_start"],
                r["period_end"] or r["observation_date"],
                r["fiscal_year"],
                r["fiscal_period"],
                "",
                "行业指标",
                p.get("published_at") or s["published_at"],
                r["id"],
                dict(
                    scope=scope,
                    quote=p.get("evidence_quote") or "",
                    document=s["title"],
                    url=public_url(s["url"]),
                    qualifier=" · ".join(
                        str(v)
                        for v in [
                            r["comparator"],
                            r["value_state"],
                            p.get("text_value"),
                        ]
                        if v
                    ),
                ),
            )
        for r in db.execute(
            "select d.*,m.fiscal_year fy,m.fiscal_period fp from derived_financials d left join metric_observation_index m on m.record_id=d.id where d.status='available'"
        ):
            inputs = json.loads(r["inputs"])
            if any((a.get("source_id") and a["source_id"] not in src) for a in inputs):
                continue
            k = key(
                "derived",
                r["entity_id"],
                r["metric"],
                r["unit"],
                r["period_start"],
                r["period_end"],
                r["valuation_date"],
                r["formula_version"],
            )
            insert(
                k,
                "derived",
                r["entity_id"],
                r["label"],
                r["value"],
                r["unit"],
                r["period_start"],
                r["period_end"],
                r["fy"],
                r["fp"],
                "",
                "计算与衍生",
                r["available_at"],
                r["id"],
                dict(
                    expression=r["formula"],
                    document="公开库计算",
                    inputs=[
                        dict(
                            title=a.get("label")
                            or NAMES.get(a.get("concept"))
                            or a.get("concept")
                            or "计算输入",
                            value=str(a.get("value", "")),
                            unit=a.get("unit", ""),
                            url=(
                                public_url(src[a["source_id"]]["url"])
                                if a.get("source_id") in src
                                else ""
                            ),
                            origin=a.get("id") if a.get("id") in valid else None,
                        )
                        for a in inputs
                    ],
                ),
            )
        covered = set()
        byacc = {acc.replace("-", ""): f for (_, acc), f in filings.items()}

        def attribution(sid):
            s = src[sid]
            es = owners.get(sid, set())
            m = re.search(r"/Archives/edgar/data/\d+/(\d{18})/", s["url"] or "")
            f = bysource.get(sid) or (byacc.get(m[1]) if m else None)
            return (
                f["entity_id"] if f else next(iter(es)) if len(es) == 1 else "",
                f["form"] if f else "",
            )

        if physical:
            with closing(readonly(physical)) as tables:
                if not tables.execute("select summary from complete").fetchone():
                    raise ValueError("incomplete table index")
                captures = dict(
                    db.execute("select url,digest from raw_captures where status=200")
                )
                for t in tables.execute("select * from material"):
                    sid = t["sid"]
                    s = src.get(sid)
                    if (
                        not s
                        or s["digest"] != t["digest"]
                        or s["url"] != t["url"]
                        or captures.get(s["url"]) != t["raw"]
                    ):
                        continue
                    grid = json.loads(zlib.decompress(t["grid"]))
                    e, form = attribution(sid)
                    words = " ".join(str(c[0]) for row in grid for c in row if c[0])
                    title = " ".join(words.split())[:95] or s["title"]
                    k = key("physical", t["url"], t["raw"], t["location"])
                    insert(
                        k,
                        "table",
                        e,
                        title,
                        None,
                        "",
                        None,
                        None,
                        None,
                        None,
                        form,
                        "原文表格",
                        s["published_at"],
                        sid,
                        dict(
                            document=s["title"],
                            url=public_url(s["url"]),
                            original=original(sid),
                            grid=grid,
                            ordinal=t["ordinal"],
                            artifact=t["artifact"],
                            location=t["location"],
                            digest=t["raw"],
                        ),
                        terms=words,
                    )
                    covered.add(sid)
        for r in db.execute(
            "select id,source_id,body,locator from passages where instr(body,'|')>0"
        ):
            sid = r["source_id"]
            if sid not in src or sid in covered:
                continue
            s = src[sid]
            e, form = attribution(sid)
            for title, table in blocks(r["body"]):
                k = key("table", sid, r["locator"], re.sub(r"\s+", " ", table))
                insert(
                    k,
                    "table",
                    e,
                    title or s["title"],
                    None,
                    "",
                    None,
                    None,
                    None,
                    None,
                    form,
                    "原文表格",
                    s["published_at"],
                    r["id"],
                    dict(
                        document=s["title"],
                        url=public_url(s["url"]),
                        original=original(sid, r["id"]),
                        table=table,
                    ),
                    terms=table,
                )
        out.executescript("""
  create index history on observations(k,observed desc);create index origin on observations(origin);
  create index dates_day on dates(day,k);create index dates_key on dates(k,day);
  create index matching on cards(lookup);create index by_company on cards(issuer,ending desc,k);
  create index by_type on cards(kind,ending desc,k);create index by_period on cards(fy,fp);
  create index by_account on cards(account);create index browse on cards(ending desc,k);
  insert into terms(terms) values('optimize');analyze;
  """)
        complete_index(out)
        out.commit()


def complete_index(out):
    # Keep disclosure date and form on the same occurrence, including comparative filings.
    out.execute("alter table dates add column form text")

    def records():
        for i, body in out.execute("select rowid,body from observations"):
            yield json.loads(zlib.decompress(body))["form"], i

    out.executemany("update dates set form=? where rowid=?", records())
    out.execute("create index if not exists dates_key on dates(k,day)")
    out.execute("create index dates_form on dates(form,day,k)")
    out.execute("create index labels on cards(words)")
    out.execute("analyze")


from functools import lru_cache
from hashlib import file_digest


def publish(source, directory, physical=None):
    source = Path(source)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    release = open_library(source).manifest["sha256"]
    dest = directory / f"{release}-{VERSION}.sqlite"
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        staged = Path(tmp) / "data"
        build(source, staged, release, physical)
        if open_library(source).manifest["sha256"] != release:
            raise ValueError("release changed")
        with staged.open("rb") as handle:
            checksum = file_digest(handle, "sha256").hexdigest()
        os.replace(staged, dest)
        dest.with_suffix(".sha256").write_text(checksum, encoding="ascii")
    return dest


_lock = threading.Lock()
_local = None
_tmp = None


@lru_cache(maxsize=4)
def _release(path, identity, manifest):
    return open_library(path).manifest["sha256"]


def identity(path):
    s = path.stat()
    return (str(path), s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def cache_root():
    # Only an explicitly configured, service-private local volume can carry
    # public verification receipts across process restarts.
    global _tmp
    root = os.environ.get("FINSIGHT_PUBLIC_INDEX_CACHE")
    if not root:
        if _tmp is None:
            _tmp = tempfile.TemporaryDirectory(prefix="financial-catalog-")
        return Path(_tmp.name)
    p = Path(root)
    if not p.is_absolute() or p.is_symlink():
        raise ValueError("invalid public cache directory")
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and (
        p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o077
    ):
        raise ValueError("public cache must be service private")
    return p


def verify_copy(path, checksum, release):
    with path.open("rb") as f:
        if file_digest(f, "sha256").hexdigest() != checksum:
            raise ValueError("index changed")
    with closing(readonly(path)) as db:
        if tuple(db.execute("select * from meta").fetchone() or ()) != (
            release,
            VERSION,
        ):
            raise ValueError("wrong release")


def index_path(source, directory, progress=None):
    global _local
    source = Path(source).resolve()
    manifest = source.with_suffix(source.suffix + ".manifest.json")

    def stage(name):
        if progress:
            progress(name)

    with _lock:
        root = cache_root()
        raw = manifest.read_bytes()
        sid = identity(source)
        # A receipt can only be produced by a successful open_library on this
        # exact immutable source and manifest. Never cache project authorization.
        ticket = sha256(
            js([sid, sha256(raw).hexdigest(), identity(manifest), VERSION]).encode()
        ).hexdigest()
        receipt = root / (ticket + ".verified")
        stage("核对公共库发布版本")
        release = (
            receipt.read_text("ascii")
            if receipt.is_file()
            else _release(source, sid, raw)
        )
        if not re.fullmatch("[a-f0-9]{64}", release):
            raise ValueError("invalid release")
        path = Path(directory) / f"{release}-{VERSION}.sqlite"
        tag = path.with_suffix(".sha256")
        checksum = tag.read_text("ascii").strip()
        if not re.fullmatch("[a-f0-9]{64}", checksum):
            raise ValueError("bad digest")
        fingerprint = (ticket, identity(path), checksum)
        dest = root / checksum
        if (
            _local
            and _local[0] == fingerprint
            and dest.is_file()
            and _local[1] == identity(dest)
        ):
            return dest
        stage("校验本地只读索引")
        # A changed source index with an unchanged sidecar must still be re-read.
        proof = root / (sha256(js(fingerprint).encode()).hexdigest() + ".ready")
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            valid = False
            if proof.is_file() and dest.is_file() and not dest.is_symlink():
                try:
                    verify_copy(dest, checksum, release)
                    valid = True
                except (OSError, ValueError, sqlite3.Error):
                    pass
            if not valid:
                stage("准备公共库本地副本")
                scratch = Path(tmp) / "data"
                shutil.copyfile(path, scratch)
                verify_copy(scratch, checksum, release)
                os.replace(scratch, dest)
            if (
                identity(source) != sid
                or manifest.read_bytes() != raw
                or identity(path) != fingerprint[1]
                or tag.read_text("ascii").strip() != checksum
            ):
                raise ValueError("release changed during preparation")
            for target in (receipt, proof):
                stamp = Path(tmp) / "stamp"
                stamp.write_text(release, encoding="ascii")
                os.replace(stamp, target)
        _local = fingerprint, identity(dest)
        return dest


FACETS = ("kind", "issuer", "sector", "fy", "fp", "form", "account", "topic")


@lru_cache(maxsize=4)
def facets(path):
    with closing(readonly(path)) as db:
        result = {
            k: [
                v
                for v, in db.execute("select distinct " + k + " from cards order by 1")
                if v
            ]
            for k in FACETS
        }
        result["form"] = [
            v for v, in db.execute("select distinct form from dates order by form") if v
        ]
        result["counts"] = dict(
            db.execute("select kind,count(*) from cards group by kind")
        )
        return result


# Paging a text search used to scan the whole catalog twice on every click.
# Keep only ordered public row numbers, scoped to the immutable file identity
# and a digest of every predicate (including exclusions). Never cache authority,
# query text, project identifiers, rendered rows, or disclosure selections.
_matches = OrderedDict()
_match_lock = threading.Lock()


def matching_page(db, stamp, where, args, offset, limit):
    key = (stamp, sha256(js([where, args]).encode()).digest())
    with _match_lock:
        ids = _matches.get(key)
        if ids is not None:
            _matches.move_to_end(key)
    if ids is None:
        cursor = db.execute("select rowid from cards" + where + " order by ending desc,k", args)
        ids = array("q", (r[0] for r in cursor))
        # At most 16 MiB of integer entries, even with many different searches.
        if len(ids) <= 131072:
            with _match_lock:
                _matches[key] = ids
                while len(_matches) > 16:
                    _matches.popitem(last=False)
    page = list(ids[offset:offset + limit])
    result = db.execute(
        "select c.summary from json_each(?) p join cards c on c.rowid=p.value order by p.key",
        (js(page),),
    )
    return len(ids), [json.loads(r[0]) for r in result]


def search(path, filters, term, omit, offset, limit):
    clauses = []
    args = []

    def add(sql, *values):
        clauses.append(sql)
        args.extend(values)

    for k in FACETS:
        if k == "form":
            continue
        if values := filters.get(k):
            add(
                k + " in (select value from json_each(?))",
                js(["" if v == "?" else v for v in values]),
            )
    for col, op in [("from_date", ">="), ("to_date", "<=")]:
        if filters.get(col):
            add("ending!='' and ending" + op + "?", filters[col][0])
    edition = []
    params = []
    if filters.get("form"):
        edition.append("form in (select value from json_each(?))")
        params.append(js(filters["form"]))
    if filters.get("published_from") or filters.get("published_to"):
        edition.append("day!='' and day between ? and ?")
        params.extend(
            [
                filters.get("published_from", [""])[0],
                filters.get("published_to", ["9999-12-31"])[0],
            ]
        )
    condition = " and ".join(edition)
    if edition:
        if filters.get("issuer") or filters.get("topic") or filters.get("fy"):
            add(
                "exists(select 1 from dates indexed by dates_key where dates.k=cards.k and "
                + condition
                + ")",
                *params,
            )
        else:
            add("k in (select k from dates where " + condition + ")", *params)
    if omit:
        add("k not in (select value from json_each(?))", js(omit))
    if term.strip():
        words = term.lower().strip().split()[:12]
        # Exact token search inside large tables, substring search for catalog labels.
        expr = " AND ".join('"' + w.replace('"', '""') + '"' for w in words)
        add(
            "(rowid in (select rowid from cards where "
            + " and ".join("instr(words,?)>0" for w in words)
            + ") or rowid in (select rowid from terms where terms match ?))",
            *words,
            expr,
        )
    where = " where " + " and ".join(clauses) if clauses else ""
    stamp = identity(Path(path)) if term.strip() else None
    with closing(readonly(path)) as db:
        if stamp is not None:
            if identity(Path(path)) != stamp:
                raise ValueError("catalog changed during search")
            count, rows = matching_page(db, stamp, where, args, offset, limit)
        else:
            count = db.execute("select count(*) from cards" + where, args).fetchone()[0]
            rows = [
                json.loads(x[0])
                for x in db.execute(
                    "select summary from cards"
                    + where
                    + " order by ending desc,k limit ? offset ?",
                    (*args, limit, offset),
                )
            ]
        if edition:
            for row in rows:
                body = db.execute(
                    "select body from observations where rowid=(select rowid from dates indexed by dates_key where k=? and "
                    + condition
                    + " order by day desc,rowid desc limit 1)",
                    (row["key"], *params),
                ).fetchone()
                hit = json.loads(zlib.decompress(body[0]))
                row.update(
                    day=hit["day"],
                    form=hit["form"],
                    value=hit["value"],
                    edition=sha256(body[0]).hexdigest(),
                )
    return dict(total=count, rows=rows)


def detail(path, k, edition=""):
    with closing(readonly(path)) as db:
        obs = db.execute(
            "select value,body from observations where k=? order by observed desc,rowid desc",
            (k,),
        )
        versions = []
        last = None
        repeated = 0
        selected = None
        for value, body in obs:
            match_edition = bool(edition and sha256(body).hexdigest() == edition)
            if match_edition:
                selected = len(versions)
            if versions and last == value:
                repeated += 1
                old = json.loads(zlib.decompress(body))
                if match_edition:
                    selected = len(versions) - 1
                    old["other"] = versions[-1].pop("other", [])
                    old, versions[-1] = versions[-1], old
                versions[-1].setdefault("other", []).append(
                    {
                        a: old.get(a)
                        for a in ("day", "form", "url", "original", "document")
                    }
                )
                continue
            last = value
            row = json.loads(zlib.decompress(body))
            for a in row.get("inputs", []):
                if origin := a.pop("origin", None):
                    hit = db.execute(
                        "select k from observations where origin=?", (origin,)
                    ).fetchone()
                    if hit:
                        a["key"] = hit[0]
            versions.append(row)
        if not versions or (edition and selected is None):
            return None
        head = json.loads(
            db.execute("select summary from cards where k=?", (k,)).fetchone()[0]
        )
        return dict(
            versions=versions,
            repeated=repeated,
            summary=head,
            selected=selected or 0,
            changed=len({norm(v["value"]) for v in versions}) > 1,
        )


def enrich(path, rows):
    # Merge only equal USD facts of the same issuer, concept and exact period.
    # Preserve a link to all comparative filings and never replace a private pin.
    with closing(readonly(path)) as db:
        for row in rows:
            if row["kind"] != "sec":
                continue
            x = row["source"]
            if x.get("raw_unit") != "美元":
                continue
            token = match(x["cik"], x["tag"], x.get("start"), x["end"], "USD")
            hits = db.execute(
                "select summary from cards where lookup=?", (token,)
            ).fetchall()
            if len(hits) != 1:
                continue
            public = json.loads(hits[0][0])
            x["catalog"] = public
            x["same"] = norm(public["value"]) == norm(x["raw"].replace(",", ""))
            if not x.get("fy"):
                x["fy"] = public["fy"]
            if not x.get("fp"):
                x["fp"] = public["fp"]


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser()
    cli.add_argument("source")
    cli.add_argument("directory")
    cli.add_argument("--physical")
    print(publish(**vars(cli.parse_args())))
