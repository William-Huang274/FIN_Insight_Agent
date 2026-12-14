"""Recompute two paired trials from public quarterly observations, offline."""
import argparse
import csv
from datetime import date
from decimal import Decimal as D
from pathlib import Path
import json
import string
import subprocess

HERE = Path(__file__).resolve().parent
RUNNER = HERE.parents[1] / "apps/workbench/frontend/dist/workbook-runner.cjs"
LABELS = ("D", "D revised", "G", "G revised")


def read():
    with (HERE / "quarters.csv").open(encoding="utf8") as f:
        rows = list(csv.DictReader(f))
    expected = [f"{t // 4}Q{t % 4 + 1}" for t in range(2023*4+2, 2026*4+3)]
    if [r["period"] for r in rows] != expected:
        raise ValueError("The fixed example requires consecutive quarters from 2023Q3 through 2026Q3")
    for row in rows:
        row["filed"] = date.fromisoformat(row["filed"])
        for name in ("operating_cash", "purchases", "change_payables"):
            row[name] = D(row[name])
            if not row[name].is_finite():
                raise ValueError(name)
    return rows


def forecast(history):
    # The caller passes only information for earlier quarters.
    def change(field):
        return (history[-1][field] + history[-2][field]
                - history[-5][field] - history[-6][field]) / 2

    operating = history[-4]["operating_cash"] + change("operating_cash")
    trend = max(D(0), history[-1]["purchases"] +
                (history[-2]["purchases"] - history[-4]["purchases"]) / 2)
    smooth = sum(r["purchases"] for r in history[-4:]) / 4
    adjustment = change("change_payables")
    base = operating - trend
    return base, operating - smooth, base - adjustment, base - adjustment / 2


def replay(rows):
    for i in range(6, len(rows)):
        if not rows[i-1]["filed"] < rows[i]["filed"]:
            raise ValueError("Unexpected reporting order")
        estimates = forecast(rows[:i])
        actual = rows[i]["operating_cash"] - rows[i]["purchases"]
        yield rows[i]["period"], actual, estimates


def score(errors):
    return sum(map(abs, errors)) / len(errors), (sum(e*e for e in errors) / len(errors)).sqrt()


def workbook(rows):
    """Rebuild a minimal input sheet for the shipped JS formula engine."""
    labels = ["Quarter / USD millions", "Operating cash", "Cash purchases", "Change in payables",
              "Actual cash after purchases", "D / original", "G / original", "D / revised", "G / revised"]
    cells = {"A"+str(i): dict(raw=v, literal=True, kind="input") for i,v in enumerate(labels, 1)}
    cols = string.ascii_uppercase[1:len(rows)+1]
    for i, (col, row) in enumerate(zip(cols, rows)):
        cells[col+"1"] = dict(raw=row["period"], literal=True, kind="input")
        for n, key in enumerate(("operating_cash", "purchases", "change_payables"), 2):
            cells[col+str(n)] = dict(raw=str(row[key]), kind="source", source=dict(
                ref=row["accession"], title="Amazon", unit="USD millions", period=row["period"]))
        cells[col+"5"] = dict(raw=f"={col}2-{col}3", kind="formula")
        if i >= 6:
            u,v,w,_,y,z = cols[i-6:i]
            op = f"{w}2+({y}2+{z}2-{u}2-{v}2)/2"
            capex = f"MAX(0,{z}3+({y}3-{w}3)/2)"
            adj = f"({y}4+{z}4-{u}4-{v}4)/2"
            cells[col+"6"] = dict(raw=f"={op}-{capex}", kind="formula")
            cells[col+"7"] = dict(raw=f"={op}-{adj}-{capex}", kind="formula")
            cells[col+"8"] = dict(raw=f"={op}-AVERAGE({w}3:{z}3)", kind="formula")
            cells[col+"9"] = dict(raw=f"={op}-{adj}/2-{capex}", kind="formula")
    for j, label in enumerate(("D", "D revised", "G", "G revised"), 10):
        cells["A"+str(j)] = dict(raw=label+" / abs error", literal=True, kind="input")
        for c in "HIJKLMN":
            cells[c+str(j)] = dict(raw=f"=ABS({c}5-{c}{(6,8,7,9)[j-10]})", kind="formula")
        cells["A"+str(j+6)] = dict(raw=label, literal=True, kind="input")
        cells["B"+str(j+6)] = dict(raw=f"=AVERAGE(H{j}:N{j})", kind="formula")
        sq = "+".join(f"{c}{j}*{c}{j}" for c in "HIJKLMN")
        cells["C"+str(j+6)] = dict(raw=f"=SQRT(({sq})/7)", kind="formula")
        cells["D"+str(j+6)] = dict(raw=f"=MAX(H{j}:N{j})", kind="formula")
    for c,label in zip("ABCD", ("Trial","MAE","RMSE","Worst")):
        cells[c+"15"] = dict(raw=label, literal=True, kind="input")
    for addr, cell in cells.items():
        line = int(addr[1:])
        style = {}
        if addr[0] != "A" and line not in (1, 15):
            style.update(number="number", decimals=0 if line <= 5 else 2)
        if line in (1, 15):
            style.update(fill="#25395B", color="#FFFFFF", bold=True)
        elif line == 5 or line in (16, 17):
            style.update(fill="#EAF1FB", color="#173357", bold=line==5)
        elif line in (18, 19):
            style.update(fill="#DAF3ED", color="#164B43", bold=True)
        if style:
            cell["format"] = style
    sheet = dict(id="cash", name="Cash", cells=cells, rows=80, cols=20,
                 freezeCols=1, freezeRows=1, widths={"0":210, **{str(i): 93 for i in range(1, 14)}}, heights={}, charts=[], scenarios=[])
    return dict(format="finsight.sheet.v1", active="cash", sheets=[sheet])


def verify_runner(rows, outcomes):
    if not RUNNER.is_file():
        raise SystemExit("In apps/workbench/frontend run npm ci and npm run build:workbook first.")
    original = workbook(rows)
    def diagnose(book):
        reply = json.loads(subprocess.run(["node", str(RUNNER)], check=True, timeout=20,
            input=json.dumps(dict(data=book, request=dict(sheet="Cash", periods=7))).encode(),
            stdout=subprocess.PIPE).stdout)
        return reply["diagnosis"]
    diagnosis = diagnose(original)
    pairs = {p["name"]: p for p in diagnosis["paired_trials"]}
    if set(pairs) != {"D", "G"} or diagnosis["periods"] != [x[0] for x in outcomes]:
        raise ValueError("Wrong comparison pairs or periods")
    for index, label in enumerate(("D", "G")):
        pair = pairs[label]
        errors = [[abs(actual-est[k]) for _, actual, est in outcomes] for k in (2*index, 2*index+1)]
        i = max(range(len(outcomes)), key=errors[1].__getitem__)
        worst = pair["worst_revised"]
        if (worst["period"] != outcomes[i][0] or D(worst["increase"]) != errors[1][i]-errors[0][i]
                or pair["improved"] != sum(a>b for a,b in zip(*errors, strict=True))):
            raise ValueError(f"Wrong worst quarter or win count for {label}")
        for j, series in enumerate(errors):
            for field, value in zip(("mae", "rmse"), score(series), strict=True):
                if abs(D(pair[field][j]) - value) > D("0.00001"):
                    raise ValueError(f"Wrong diagnostic {label} {field}")
    ambiguous = workbook(rows)
    ambiguous["sheets"][0]["cells"]["A9"]["raw"] = "D / revised"
    if diagnose(ambiguous)["paired_trials"]:
        raise ValueError("Duplicated or missing labels must not be paired")
    for n, formula in enumerate(("=D2+(F2+G2-B2-C2)/2-AVERAGE(D3:G3)",
                                "=D2+(F2+G2-B2-C2)/2-(F4+G4-B4-C4)/4-MAX(0,G3+(F3-D3)/2)")):
        req = dict(sheet="Cash", start=f"H{6+n}", end=f"N{6+n}", actual="H5", period="H1",
                   unit="USD millions", reason="Paired historical replay", replacement=formula)
        reply = json.loads(subprocess.run(["node", str(RUNNER)], check=True, timeout=20,
            input=json.dumps(dict(data=original, request=req)).encode(), stdout=subprocess.PIPE).stdout)
        if "error" in reply:
            raise ValueError(reply["error"])
        report = reply["report"]
        for (period, actual, est), saved in zip(outcomes, report["rows"], strict=True):
            old, new = est[n*2:n*2+2]
            if saved[0] != period or list(map(D, saved[1:])) != [actual, old, new, actual-old, actual-new]:
                raise ValueError(f"Workbook mismatch in {period}")
        for j, key in enumerate(("baseline", "proposed")):
            metrics = score([actual - est[n*2+j] for _, actual, est in outcomes])
            for field, value in zip(("mae", "rmse"), metrics):
                if abs(D(report[key][field]) - value) > D("0.00001"):
                    raise ValueError(f"{key} {field} mismatch")
    print("Workbook verified: both pairs, seven quarters, all forecasts, errors and scores.")


def export_xlsx(path, rows, outcomes):
    """Optional formula workbook for Excel and the Workbench importer."""
    import xlsxwriter

    if path.suffix.lower() != ".xlsx":
        raise SystemExit("Choose a new .xlsx file")
    labels = ["Period / USD mn", "Operating cash", "Cash purchases", "Change in payables",
              "Actual cash after purchases", "D / original", "G / original", "D / revised", "G / revised",
              "D / absolute error", "D revised / abs error", "G / absolute error", "G revised / abs error"]
    raw = workbook(rows)["sheets"][0]["cells"]
    with path.open("xb") as stream, xlsxwriter.Workbook(stream) as book:
        ws = book.add_worksheet("Amazon")
        ws.freeze_panes(1, 1)
        ws.hide_gridlines(2)
        ws.set_column("A:A", 27)
        ws.set_column("B:N", 14)
        head = book.add_format(dict(bg_color="#142F49", font_color="#FFFFFF", bold=True))
        num = "#,##0.00;[Red](#,##0.00);0.00"
        value = book.add_format(dict(num_format=num, font_color="#165A98"))
        calc = book.add_format(dict(num_format=num, font_color="#172D42"))
        chosen = book.add_format(dict(num_format=num, bg_color="#E0F4F0", font_color="#145D54"))
        for r, label in enumerate(labels):
            ws.write(r, 0, label, head)
        sources = book.add_worksheet("Sources")
        sources.set_column("A:C", 28)
        sources.set_column("D:D", 110)
        sources.write_row(0, 0, ["Period", "SEC accession", "Filed", "SEC index (copy URL)"], head)
        for i, row in enumerate(rows, 1):
            col = string.ascii_uppercase[i]
            ws.write(0, i, row["period"], head)
            for k in range(2, 5):
                ws.write_number(k-1, i, float(raw[col+str(k)]["raw"]), value)
            actual = row["operating_cash"] - row["purchases"]
            ws.write_formula(4, i, raw[col+"5"]["raw"], calc, float(actual))
            accession = row["accession"]
            url = "https://www.sec.gov/Archives/edgar/data/1018724/" + accession.replace("-", "") + "/" + accession + "-index.htm"
            sources.write(i, 0, row["period"])
            # Preserve provenance as text. Live hyperlinks create external relationships,
            # which the workbook importer deliberately refuses.
            sources.write_string(i, 1, accession)
            sources.write_string(i, 3, url)
            sources.write(i, 2, row["filed"].isoformat())
            if i < 7:
                continue
            d, d_new, g, g_new = outcomes[i-7][2]
            for k, number in ((6,d),(7,g)):
                ws.write_formula(k-1, i, raw[col+str(k)]["raw"], calc, float(number))
            a,b,c,_,e,f = string.ascii_uppercase[i-6:i]
            revised = f"={c}2+({e}2+{f}2-{a}2-{b}2)/2-AVERAGE({c}3:{f}3)"
            ws.write_formula(7, i, revised, chosen, float(d_new))
            ws.write_formula(8, i, f"={c}2+({e}2+{f}2-{a}2-{b}2)/2-({e}4+{f}4-{a}4-{b}4)/4-MAX(0,{f}3+({e}3-{c}3)/2)", chosen, float(g_new))
            for r, (k, prediction) in enumerate([(6,d),(8,d_new),(7,g),(9,g_new)], 9):
                ws.write_formula(r, i, f"=ABS({col}5-{col}{k})", calc, float(abs(actual-prediction)))
        for j, label in enumerate(["Trial", "MAE", "RMSE", "Worst"]):
            ws.write(14, j, label, head)
        for n, label in enumerate(LABELS):
            errors = [a-est[n] for _,a,est in outcomes]
            mae, rmse = score(errors)
            r = 10+n
            region = f"H{r}:N{r}"
            squares = "+".join(f"{x}{r}*{x}{r}" for x in "HIJKLMN")
            ws.write(15+n, 0, label)
            for j, (formula, result) in enumerate([(f"=AVERAGE({region})", mae),
                    (f"=SQRT(({squares})/7)", rmse), (f"=MAX({region})", max(map(abs, errors)))], 1):
                ws.write_formula(15+n, j, formula, chosen if n%2 else calc, float(result))
        ws.write("A21", "Historical replay only. Use the Sources sheet to verify the filings. Blue numbers are inputs.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", action="store_true", help="Also check the FinSight formula engine")
    parser.add_argument("--xlsx", type=Path, help="Write a new Excel file with input cells and formulas")
    parser.add_argument("--example", type=Path, help="Write the read-only starter template for the workbench")
    args = parser.parse_args()
    rows = read()
    outcomes = list(replay(rows))
    print("USD millions. Error = actual minus estimate. Negative means an overestimate.")
    print("Quarter     Actual", *(f"{label:>13}" for label in LABELS))
    for period, actual, estimates in outcomes:
        print(period, f"{actual:11.2f}", *(f"{actual-e:13.2f}" for e in estimates))
    values = [score([a-e[i] for _,a,e in outcomes]) for i in range(4)]
    for metric, series in zip(("MAE", "RMSE"), zip(*values)):
        print(f"{metric:<18}", *(f"{x:13.2f}" for x in series))
    if args.example:
        with args.example.open("x", encoding="utf8") as output:
            json.dump(workbook(rows), output)
    if args.xlsx:
        export_xlsx(args.xlsx, rows, outcomes)
    if args.workbook:
        verify_runner(rows, outcomes)


if __name__ == "__main__":
    main()
