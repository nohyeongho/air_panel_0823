import html
import os
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

import requests


BASE_URL = "https://kr.lgeaircon.com"
LIST_URL = f"{BASE_URL}/gcac.ptnsupport.imagelibrary.RetrieveImageLibraryList.dev"
DOWNLOAD_URL = f"{BASE_URL}/gcac.common.FileAllDownload.dev"
INQUIRY_URL = f"{BASE_URL}/gcac.ptnsupport.inquirycount.UpdateInquiryCount.ajax"
SAVE_DIR = Path(__file__).resolve().parent / "downloaded_images"


class ImageTableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_target_table = False
        self.in_tbody = False
        self.in_tr = False
        self.in_td = False
        self.current_td_text = []
        self.current_row_cells = []
        self.current_row_onclick = ""
        self.rows = []

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        if tag == "table" and "tb_style1" in attr_dict.get("class", ""):
            self.in_target_table = True
        elif self.in_target_table and tag == "tbody":
            self.in_tbody = True
        elif self.in_tbody and tag == "tr":
            self.in_tr = True
            self.current_row_cells = []
            self.current_row_onclick = ""
        elif self.in_tr and tag == "td":
            self.in_td = True
            self.current_td_text = []
        elif self.in_td and tag == "a":
            onclick = attr_dict.get("onclick", "")
            if "fncDetail" in onclick:
                self.current_row_onclick = onclick

    def handle_endtag(self, tag):
        if tag == "table" and self.in_target_table:
            self.in_target_table = False
            self.in_tbody = False
        elif tag == "tbody" and self.in_tbody:
            self.in_tbody = False
        elif tag == "tr" and self.in_tr:
            self.in_tr = False
            if len(self.current_row_cells) >= 7:
                self.rows.append((self.current_row_cells, self.current_row_onclick))
        elif tag == "td" and self.in_td:
            self.in_td = False
            cell_text = " ".join("".join(self.current_td_text).split())
            self.current_row_cells.append(html.unescape(cell_text))

    def handle_data(self, data):
        if self.in_td:
            self.current_td_text.append(data)


def sanitize_name(name, max_len=80):
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip(" .")
    if not cleaned:
        return "untitled"
    return cleaned[:max_len]


def get_session_via_browser():
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
    except ImportError as exc:
        raise RuntimeError("selenium 패키지가 설치되어 있지 않습니다.") from exc

    options = Options()
    options.add_argument("--start-maximized")
    driver = webdriver.Chrome(options=options)
    try:
        driver.get(f"{BASE_URL}/gcac.common.index.dev")
        print("\n[안내] 열린 Chrome 창에서 로그인을 완료해 주세요.")
        print("로그인 후 '이미지 자료' 목록이 보이면 이 터미널에서 Enter를 누르세요.")
        input("준비되면 Enter 키를 누르세요... ")

        session = requests.Session()
        user_agent = driver.execute_script("return navigator.userAgent;")
        session.headers.update({
            "User-Agent": user_agent,
            "Referer": LIST_URL,
        })
        for cookie in driver.get_cookies():
            session.cookies.set(
                cookie["name"],
                cookie["value"],
                domain=cookie.get("domain"),
                path=cookie.get("path", "/"),
            )
        return session
    finally:
        driver.quit()


def get_session_via_cookie_string(raw_cookie):
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": LIST_URL,
    })
    for part in raw_cookie.split(";"):
        if "=" in part:
            name, value = part.strip().split("=", 1)
            session.cookies.set(name.strip(), value.strip(), domain="kr.lgeaircon.com")
    return session


def parse_items(html_text):
    if "tb_style1" not in html_text:
        return None
    parser = ImageTableParser()
    parser.feed(html_text)
    items = []
    for cells, onclick in parser.rows:
        article_match = re.search(r"fncUpdateInquiryCount\('(\d+)'\)", onclick)
        file_match = re.search(r"fncDetail\('(\d+)'\)", onclick)
        if not file_match:
            continue
        items.append({
            "no": cells[0],
            "category": cells[1],
            "product_type": cells[2],
            "product_line": cells[3],
            "title": cells[4],
            "reg_date": cells[6],
            "article_no": article_match.group(1) if article_match else "",
            "file_seq": file_match.group(1),
        })
    return items


def fetch_all_items(session):
    all_items = []
    seen_seqs = set()
    target_row = 1

    while True:
        payload = {
            "topLogin": "topLogin",
            "navMenuCode": "M050103",
            "selectMenuId": "M050204",
            "menuCode": "M05",
            "menuUrl": "/gcac.ptnsupport.imagelibrary.RetrieveImageLibraryList.dev",
            "pageCode": "KR",
            "countryCode": "KR",
            "pageSpec": "frontPage",
            "targetRow": str(target_row),
            "devonOrderBy": "",
        }
        resp = session.post(LIST_URL, data=payload, timeout=30)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"

        items = parse_items(resp.text)
        if items is None:
            raise RuntimeError(
                "목록 테이블을 찾을 수 없습니다. 로그인이 풀렸거나 권한이 없는 세션입니다."
            )
        if not items:
            break

        new_count = 0
        for item in items:
            key = (item["no"], item["file_seq"])
            if key not in seen_seqs:
                seen_seqs.add(key)
                all_items.append(item)
                new_count += 1

        print(f"[목록 수집] targetRow={target_row} -> {len(items)}건 확인 (누적 {len(all_items)}건)")
        if new_count == 0 or len(items) < 15:
            break

        target_row += 15
        time.sleep(0.7)

    return all_items


def extract_filename(content_disposition, fallback_name):
    if not content_disposition:
        return fallback_name

    utf8_match = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", content_disposition)
    if utf8_match:
        return sanitize_name(unquote(utf8_match.group(1)), max_len=150)

    basic_match = re.search(r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;]+)', content_disposition)
    if basic_match:
        raw_name = (basic_match.group(1) or basic_match.group(2)).strip()
        for enc in ("utf-8", "cp949", "euc-kr"):
            try:
                decoded = raw_name.encode("latin-1").decode(enc)
                return sanitize_name(decoded, max_len=150)
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
        return sanitize_name(raw_name, max_len=150)

    return fallback_name


def download_item(session, item, save_root):
    if item["article_no"]:
        try:
            session.post(
                INQUIRY_URL,
                data={
                    "articleNo": item["article_no"],
                    "mesTName": "t_marketing",
                    "menuN": "IL",
                },
                timeout=10,
            )
        except requests.RequestException:
            pass

    params = {
        "subMenu": "T_MARKETING_ATTFILE",
        "attachFileSeqNo": item["file_seq"],
    }
    resp = session.get(DOWNLOAD_URL, params=params, stream=True, timeout=60)
    resp.raise_for_status()

    content_type = resp.headers.get("Content-Type", "").lower()
    if "text/html" in content_type:
        resp.close()
        raise RuntimeError("HTML 응답이 반환되었습니다 (세션 만료 또는 파일 없음).")

    category_dir = sanitize_name(item["category"])
    type_dir = sanitize_name(item["product_type"])
    target_dir = save_root / category_dir / type_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    fallback = f"{sanitize_name(item['no'])}_{sanitize_name(item['title'])}_{item['file_seq']}.bin"
    orig_filename = extract_filename(resp.headers.get("Content-Disposition", ""), fallback)
    final_name = f"[{item['no'].zfill(3)}] {sanitize_name(item['title'], 60)}_{orig_filename}"
    final_path = target_dir / final_name

    if final_path.exists() and final_path.stat().st_size > 0:
        resp.close()
        return "skipped", final_path

    temp_path = final_path.with_suffix(final_path.suffix + ".part")
    try:
        with open(temp_path, "wb") as fp:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    fp.write(chunk)
        if temp_path.stat().st_size == 0:
            temp_path.unlink(missing_ok=True)
            raise RuntimeError("다운로드된 파일 크기가 0바이트입니다.")
        temp_path.replace(final_path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    finally:
        resp.close()

    return "downloaded", final_path


def main():
    print("=== LG전자 시스템에어컨 이미지 자료 일괄 다운로드 ===")
    print("1. 브라우저(Chrome)를 새로 열어 직접 로그인 후 진행 (추천)")
    print("2. 기존 브라우저에서 복사한 Cookie 문자열로 진행")
    choice = input("방식을 선택하세요 (1 또는 2): ").strip()

    if choice == "1":
        session = get_session_via_browser()
    elif choice == "2":
        cookie_str = input("Cookie 헤더 값을 붙여넣으세요: ").strip()
        if not cookie_str:
            print("쿠키 값이 비어 있어 종료합니다.")
            return
        session = get_session_via_cookie_string(cookie_str)
    else:
        print("잘못된 선택입니다.")
        return

    print("\n전체 목록을 조회하는 중...")
    try:
        items = fetch_all_items(session)
    except Exception as exc:
        print(f"[오류] 목록 조회 실패: {exc}")
        return

    print(f"\n총 {len(items)}건의 자료를 찾았습니다. 다운로드를 시작합니다.")
    print(f"저장 경로: {SAVE_DIR}\n")

    downloaded_cnt = 0
    skipped_cnt = 0
    failed_items = []

    for idx, item in enumerate(items, start=1):
        label = f"[{idx}/{len(items)}] No.{item['no']} {item['title']}"
        try:
            status, path = download_item(session, item, SAVE_DIR)
            if status == "skipped":
                skipped_cnt += 1
                print(f"{label} -> 건너뜀 (이미 존재)")
            else:
                downloaded_cnt += 1
                print(f"{label} -> 완료 ({path.name})")
        except Exception as exc:
            failed_items.append((item, str(exc)))
            print(f"{label} -> 실패: {exc}")

        time.sleep(1.5)

    print("\n=== 작업 완료 ===")
    print(f"신규 다운로드: {downloaded_cnt}건")
    print(f"이미 존재(건너뜀): {skipped_cnt}건")
    print(f"실패: {len(failed_items)}건")

    if failed_items:
        print("\n[실패 목록]")
        for item, reason in failed_items:
            print(f"- No.{item['no']} {item['title']} (seq={item['file_seq']}): {reason}")


if __name__ == "__main__":
    main()
