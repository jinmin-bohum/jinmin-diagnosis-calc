#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AIA 공시실에서 달러연금 공시이율을 읽어 세 페이지의 AIA_RATE를 갱신한다.

  index.html  (진민 님 메인 계산기)
  juwon/index.html  (김주원 님 전용)
  jinseok/index.html (박진석 님 전용)

세 페이지 모두 같은 `var AIA_RATE = { ... };` 한 줄에서 이율을 읽으므로,
이 스크립트가 세 파일의 AIA_RATE를 같은 값으로 맞춘다. 개인 페이지가 아직 없는
체크아웃에서는 그 파일만 건너뛴다.

- 표준 라이브러리만 사용한다 (외부 패키지 금지).
- GitHub Actions(.github/workflows/annuity-rate.yml)에서 매월 1일·16일 09:10 KST에 실행된다.

종료코드
  0 : 값이 같아 변경 없음, 또는 값이 바뀌어 페이지를 고침
  1 : 수집·파싱 실패 (페이지는 건드리지 않음), 또는 AIA_RATE 객체를 찾지 못함
"""

import re
import sys
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

URL = (
    "https://mypage.aia.co.kr/AIAHomepage/disclosure/our-products/"
    "interest-rate/interest-rate-linked.do"
)
BASE_DIR = Path(__file__).resolve().parent.parent
INDEX_PATHS = [
    Path("index.html"),
    Path("juwon") / "index.html",
    Path("jinseok") / "index.html",
]
USER_AGENT = "Mozilla/5.0 (compatible; jinmin-diagnosis-calc rate bot)"

MONTHLY_KEYWORD = "매월준비하는"          # (무) AIA 글로벌 (파워) 매월준비하는 미국달러 연금보험
LUMP_KEYWORD = "달러로 받는 연금보험III"  # (무) AIA 달러로 받는 연금보험III

MONTH_RE = re.compile(r"^(\d{4})\.(\d{1,2})$")
RANGE_RE = re.compile(
    r"^(\d{4})\.(\d{1,2})\.(\d{1,2})\s*~\s*(\d{4})\.(\d{1,2})\.(\d{1,2})$"
)
RATE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
RATE_OBJECT_RE = re.compile(r"(var\s+AIA_RATE\s*=\s*)(\{[^}]*\})")


class TableCollector(HTMLParser):
    """문서 순서대로 (직전 제목, 표의 행들)을 모은다."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.heading = ""
        self.tables = []
        self._in_heading = False
        self._heading_buf = []
        self._table = None
        self._row = None
        self._cell = False
        self._cell_buf = []

    def handle_starttag(self, tag, attrs):
        if tag in ("h5", "h6"):
            self._in_heading = True
            self._heading_buf = []
        elif tag == "table":
            self._table = {"heading": self.heading.strip(), "rows": []}
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = True
            self._cell_buf = []
        elif tag == "br" and self._cell:
            self._cell_buf.append(" ")

    def handle_endtag(self, tag):
        if tag in ("h5", "h6") and self._in_heading:
            self._in_heading = False
            self.heading = " ".join("".join(self._heading_buf).split())
        elif tag in ("td", "th") and self._cell:
            text = " ".join("".join(self._cell_buf).split())
            if self._row is not None:
                self._row.append(text)
            self._cell = False
        elif tag == "tr" and self._row is not None:
            if self._table is not None:
                self._table["rows"].append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None

    def handle_data(self, data):
        if self._in_heading:
            self._heading_buf.append(data)
        if self._cell:
            self._cell_buf.append(data)


def fail(message):
    print("실패: " + message, file=sys.stderr)
    sys.exit(1)


def fetch(url, attempts=3):
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "ko-KR,ko;q=0.9",
    }
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=30) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    last_error = "HTTP %s" % status
                else:
                    return response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            last_error = "HTTP %s" % error.code
        except (urllib.error.URLError, OSError) as error:
            last_error = "연결 오류: %s" % error
        if attempt < attempts:
            print("받기 실패(%s), %d초 뒤 재시도" % (last_error, attempt * 3))
            time.sleep(attempt * 3)
    fail("공시실 페이지를 받지 못했습니다 (%s) %s" % (last_error, url))


def column_index(header, *keywords):
    for index, cell in enumerate(header):
        if all(keyword in cell for keyword in keywords):
            return index
    return None


def parse_rate(cell):
    match = RATE_RE.search(cell or "")
    if not match:
        return None
    value = float(match.group(1))
    if not 0 < value < 30:  # 공시이율로 말이 안 되는 값은 파싱 오류로 본다
        return None
    return value


def pick_latest(candidates, label):
    """candidates: [(정렬키, 값 dict, 표 제목)] 중 가장 최근 기간을 고른다."""
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    latest_key = candidates[0][0]
    newest = [item for item in candidates if item[0] == latest_key]
    values = {tuple(sorted(item[1].items())) for item in newest}
    if len(values) > 1:
        print(
            "주의: 같은 최신 기간에 %s 값이 여러 개입니다: %s"
            % (label, [item[1] for item in newest])
        )
    print(
        "%s: 최신 기간 후보 %d개 / 최신 %s (표 제목: %s)"
        % (label, len(candidates), latest_key, newest[0][2][:70])
    )
    return newest[0][1]


def collect_monthly(tables):
    candidates = []
    for table in tables:
        if MONTHLY_KEYWORD not in table["heading"]:
            continue
        rows = table["rows"]
        if not rows:
            continue
        header, body = rows[0], rows[1:]
        rate_col = column_index(header, "적용이율")
        if rate_col is None:
            rate_col = 3 if len(header) > 3 else len(header) - 1
        for row in body:
            if len(row) <= rate_col:
                continue
            match = MONTH_RE.match(row[0].strip())
            rate = parse_rate(row[rate_col])
            if not match or rate is None:
                continue
            year, month = int(match.group(1)), int(match.group(2))
            candidates.append(((year, month, 1), {"rate": rate, "year": year, "month": month}, table["heading"]))
    return pick_latest(candidates, "월납 적용이율")


def collect_lump(tables):
    candidates = []
    for table in tables:
        if LUMP_KEYWORD not in table["heading"]:
            continue
        rows = table["rows"]
        if not rows:
            continue
        header, body = rows[0], rows[1:]
        ten_col = column_index(header, "10년")
        twenty_col = column_index(header, "20년")
        if ten_col is None or twenty_col is None:
            continue
        for row in body:
            if max(ten_col, twenty_col) >= len(row):
                continue
            match = RANGE_RE.match(row[0].strip())
            ten, twenty = parse_rate(row[ten_col]), parse_rate(row[twenty_col])
            if not match or ten is None or twenty is None:
                continue
            start = tuple(int(match.group(i)) for i in (1, 2, 3))
            end = tuple(int(match.group(i)) for i in (4, 5, 6))
            candidates.append(
                (start, {"lump10": ten, "lump20": twenty, "start": start, "end": end}, table["heading"])
            )
    return pick_latest(candidates, "이율확정형(10년/20년)")


def read_rates(html):
    collector = TableCollector()
    collector.feed(html)
    collector.close()

    monthly = collect_monthly(collector.tables)
    if monthly is None:
        fail("공시실 페이지에서 '(무) AIA 글로벌 매월준비하는 미국달러 연금보험' 적용이율을 찾지 못했습니다 (페이지 구조 변경 의심)")
    lump = collect_lump(collector.tables)
    if lump is None:
        fail("공시실 페이지에서 '(무) AIA 달러로 받는 연금보험III' 10년/20년 이율확정형 값을 찾지 못했습니다 (페이지 구조 변경 의심)")

    month = "%04d.%02d" % (monthly["year"], monthly["month"])
    start, end = lump["start"], lump["end"]
    date = "%04d.%02d.%02d~%02d.%02d" % (start[0], start[1], start[2], end[1], end[2])

    rates = {
        "monthly": monthly["rate"],
        "lump10": lump["lump10"],
        "lump20": lump["lump20"],
        "month": month,
        "date": date,
    }
    print(
        "공시실 값: 월납 %s%% (%s) / 10년 확정 %s%% / 20년 확정 %s%% (%s)"
        % (num(rates["monthly"]), month, num(rates["lump10"]), num(rates["lump20"]), date)
    )

    today = time.gmtime()
    period_year, period_month = start[0], start[1]
    age_days = (
        (today.tm_year - period_year) * 12 + (today.tm_mon - period_month)
    )
    if age_days >= 2:
        print("주의: 최신 적용기간(%s)이 이번 달보다 %d개월 이전입니다. 공시실 갱신이 늦었는지 확인하세요." % (date, age_days))
    return rates


def num(value):
    return ("%.4f" % value).rstrip("0").rstrip(".")


def render(rates):
    return (
        "monthly: %s, lump10: %s, lump20: %s, month: '%s', date: '%s'"
        % (
            num(rates["monthly"]),
            num(rates["lump10"]),
            num(rates["lump20"]),
            rates["month"],
            rates["date"],
        )
    )


def main():
    print("공시실 확인: " + URL)
    page = fetch(URL)
    rates = read_rates(page)

    targets = []
    for rel in INDEX_PATHS:
        path = BASE_DIR / rel
        if path.is_file():
            targets.append((rel, path))
        else:
            print("건너뜀: %s 이(가) 없습니다" % rel)
    if not targets:
        fail("갱신할 index.html을 하나도 찾지 못했습니다: %s" % BASE_DIR)

    updated = "{ " + render(rates) + " }"
    dry_run = "--dry-run" in sys.argv
    changed, broken = [], []

    for rel, path in targets:
        html = path.read_text(encoding="utf-8")
        match = RATE_OBJECT_RE.search(html)
        if not match:
            broken.append(str(rel))
            print("주의: %s에서 var AIA_RATE = { ... }; 를 찾지 못했습니다" % rel)
            continue
        current = " ".join(match.group(2).split())
        if current == " ".join(updated.split()):
            print("변경 없음: %s" % rel)
            continue
        print("%s 현재: %s" % (rel, current))
        print("%s 새 값 : %s" % (rel, updated))
        if dry_run:
            continue
        path.write_text(html[: match.start(2)] + updated + html[match.end(2):], encoding="utf-8")
        changed.append(str(rel))
        print("%s의 AIA_RATE를 고쳤습니다" % rel)

    if broken:
        fail("AIA_RATE 객체를 찾지 못한 파일이 있습니다: %s" % ", ".join(broken))
    if dry_run:
        print("--dry-run: 파일을 고치지 않았습니다")
    elif changed:
        print("고친 파일 %d곳: %s" % (len(changed), ", ".join(changed)))
    else:
        print("변경 없음: 세 페이지의 AIA_RATE가 이미 공시실 값과 같습니다")
    return 0


if __name__ == "__main__":
    sys.exit(main())
