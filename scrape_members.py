"""
Skool メンバー情報スクレイピングスクリプト
対象: https://www.skool.com/notion-guild-5856/-/members
出力: members.csv
"""

import csv
import json
import asyncio
import re
from pathlib import Path
from playwright.async_api import async_playwright

TARGET_GROUP = "https://www.skool.com/notion-guild-5856"
TARGET_MEMBERS = "https://www.skool.com/notion-guild-5856/-/members"
OUTPUT_CSV = Path(__file__).parent / "members.csv"
COOKIES_FILE = Path(__file__).parent / "skool_cookies.json"


async def scroll_to_load_all(page):
    """全メンバーが読み込まれるまでスクロール"""
    prev_count = 0
    no_change = 0
    while no_change < 4:
        links = await page.locator("a[href*='/@']").all()
        urls = set()
        for l in links:
            href = await l.get_attribute("href") or ""
            if "/@" in href:
                urls.add(href)
        count = len(urls)
        print(f"  スクロール中... {count} 件")
        if count == prev_count:
            no_change += 1
        else:
            no_change = 0
            prev_count = count
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(1500)
    return count


async def extract_from_list_page(page) -> list[dict]:
    """メンバー一覧ページからカード情報を一括取得"""
    members = []

    # メンバーカードを特定する
    # Skoolのカード構造: 各メンバーは /@username リンクを持つコンテナ
    member_blocks = await page.evaluate("""
        () => {
            const results = [];
            // /@username?g= のリンクを含む要素を探す
            const allLinks = document.querySelectorAll('a[href*="/@"][href*="?g="]');
            const seen = new Set();

            for (const link of allLinks) {
                const href = link.getAttribute('href');
                // 重複除去: ユーザー名でユニーク化
                const username = href.split('/@')[1].split('?')[0];
                if (seen.has(username)) continue;
                seen.add(username);

                // このリンクを含む最も近い「カード」コンテナを探す
                let card = link.closest('[class*="member"], [class*="user"], [class*="card"], li, article');
                if (!card) card = link.parentElement?.parentElement?.parentElement;

                const text = card ? card.innerText : link.closest('div')?.innerText || '';
                const lines = text.split('\\n').map(l => l.trim()).filter(l => l);

                // 名前リンクのテキストを取得
                const nameEl = card ? card.querySelector('a[href*="/@"] span, a[href*="/@"] h3, a[href*="/@"] p') : null;
                const name = nameEl ? nameEl.innerText.trim() : '';

                results.push({
                    username: username,
                    profile_url: 'https://www.skool.com/@' + username,
                    full_text: text,
                    lines: lines,
                    name_from_link: name,
                    href: href
                });
            }
            return results;
        }
    """)

    for block in member_blocks:
        lines = block["lines"]
        username = block["username"]

        member = {
            "name": "",
            "username": username,
            "bio": "",
            "joined_date": "",
            "level": "",
            "score": "",
            "sns_links": "",
            "profile_url": f"https://www.skool.com/@{username}?g=notion-guild-5856",
        }

        # ユーザー名行を除いたテキスト行を解析
        at_username = f"@{username}"
        name_found = False
        bio_lines = []

        for line in lines:
            # レベル数字だけの行
            if re.match(r'^\d+$', line) and len(line) <= 3:
                member["level"] = f"Level {line}"
                continue

            # ユーザー名行 (@xxx) はスキップ
            if line == at_username:
                continue

            # CHAT ボタンテキスト
            if line in ("CHAT", "LOG IN"):
                continue

            # Active xxx ago
            if line.lower().startswith("active"):
                continue

            # Joined 日付
            if line.startswith("Joined"):
                member["joined_date"] = line
                continue

            # 名前 (最初の有意なテキスト行)
            if not name_found and len(line) >= 2:
                member["name"] = line
                name_found = True
                continue

            # それ以外はbio候補
            bio_lines.append(line)

        # bioは最初の意味あるテキスト
        bio = " ".join(bio_lines).strip()
        if bio:
            member["bio"] = bio[:500]  # 500文字制限

        members.append(member)

    return members


async def get_sns_links(page, username: str) -> str:
    """個別プロフィールからSNSリンクを取得"""
    url = f"https://www.skool.com/@{username}?g=notion-guild-5856"
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        await page.wait_for_timeout(800)

        sns_domains = ["twitter.com", "x.com", "instagram.com", "linkedin.com",
                       "youtube.com", "facebook.com", "tiktok.com", "github.com",
                       "threads.net", "linktree", "lit.link", "lnk.bio"]
        links = []
        all_links = await page.locator("a[href]").all()
        for link_el in all_links:
            href = (await link_el.get_attribute("href")) or ""
            if any(d in href for d in sns_domains):
                links.append(href)
        return " | ".join(sorted(set(links)))
    except Exception as e:
        return ""


async def scrape_members():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=100)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
        )

        # 保存済みクッキーを読み込む
        if COOKIES_FILE.exists():
            cookies = json.load(open(COOKIES_FILE))
            await context.add_cookies(cookies)
            print(f"クッキー読み込み済み: {COOKIES_FILE}")
        else:
            print("[!] クッキーファイルが見つかりません。先にlogin_and_save_cookies.pyを実行してください。")

        page = await context.new_page()

        print(f"\nメンバーページを開いています: {TARGET_MEMBERS}")
        await page.goto(TARGET_MEMBERS, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(2000)

        title = await page.title()
        print(f"タイトル: {title}")

        if "404" in title or "Error" in title:
            print("\n[!] ページが開けませんでした。ログイン状態を確認してください。")
            print("    ブラウザでSkoolにログインしてEnterを押してください...")
            input()
            await page.goto(TARGET_MEMBERS, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2000)
            # クッキーを更新保存
            cookies = await context.cookies()
            json.dump(cookies, open(COOKIES_FILE, "w"))

        # 全メンバーが読み込まれるまでスクロール
        print("\n全メンバーが読み込まれるまでスクロールします...")
        total = await scroll_to_load_all(page)
        print(f"スクロール完了: 約 {total} 件の/@リンクを検出")

        # メンバー情報を一括抽出
        print("\nメンバーカードからデータを抽出中...")
        members = await extract_from_list_page(page)
        print(f"抽出完了: {len(members)} 件")

        # SNSリンクを取得（任意・時間がかかる）
        fetch_sns = input(f"\nSNSリンクを各プロフィールから取得しますか？({len(members)}件分・時間がかかります) [y/N]: ").strip().lower()
        if fetch_sns == "y":
            print("SNSリンクを取得中...")
            for i, member in enumerate(members, 1):
                print(f"  [{i}/{len(members)}] @{member['username']}")
                sns = await get_sns_links(page, member["username"])
                member["sns_links"] = sns
                await page.wait_for_timeout(500)

        await browser.close()

    # CSV保存
    fieldnames = ["name", "username", "bio", "joined_date", "level", "score", "sns_links", "profile_url"]
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(members)

    print(f"\n完了! {len(members)} 件 -> {OUTPUT_CSV}")

    # 結果プレビュー
    print("\n--- 先頭5件 ---")
    for m in members[:5]:
        print(f"  {m['name']} (@{m['username']}) {m['level']} | {m['joined_date']}")
        if m["bio"]:
            print(f"    bio: {m['bio'][:60]}...")

    return members


if __name__ == "__main__":
    asyncio.run(scrape_members())
