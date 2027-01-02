"""中英两套词条：对得齐、代码里用的都有、没有多余的；英文服务下页面读到的东西不带中文。"""
import io
import json
import re
import subprocess
import sys
import tempfile
import tokenize
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parent.parent / "src" / "heimdl"
sys.path.insert(0, str(SRC))

import texts                        # noqa: E402
from core import Store              # noqa: E402

CJK = re.compile("[　-〿一-鿿＀-￯]")
NAMESPACES = {key.split(".")[0] for key in texts.CATALOG["en"]}
NOT_KEYS = {"state.json", "server.py"}      # 长得像词条键的文件名


def literals():
    """代码里所有字符串字面量（Python 用分词，页面脚本按引号取），和 named('x') 这种按前缀取的。"""
    found, prefixes = set(), set()
    for path in SRC.rglob("*.py"):
        for token in tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline):
            if token.type == tokenize.STRING and not token.string.startswith(('"""', "'''")):
                found.add(token.string.lstrip("rbfRBF")[1:-1])
    script = (SRC / "web" / "app.js").read_text(encoding="utf-8")
    found.update(re.findall(r"'([A-Za-z0-9_.]+)'", script))
    prefixes.update(name + "." for name in re.findall(r"named\('(\w+)'\)", script))
    prefixes.update(value for value in found if value.endswith(".") and value[:-1] in NAMESPACES)
    return found, prefixes


def names_in(entry):
    """词条里的占位符。英文“and {more} more”里的 more 和中文的 n 说的是同一个数。"""
    values = entry.values() if isinstance(entry, dict) else [entry]
    return {"n" if name == "more" else name for value in values for name in re.findall(r"\{(\w+)\}", value)}


class Catalog(unittest.TestCase):
    def test_both_languages_have_the_same_entries_and_placeholders(self):
        zh, en = texts.CATALOG["zh"], texts.CATALOG["en"]
        self.assertEqual(sorted(set(zh) ^ set(en)), [])
        # 单复数的英文里可以只有一种写法带数字
        self.assertEqual([key for key in zh if names_in(zh[key]) != names_in(en[key])], [])

    def test_every_key_in_the_code_exists_and_every_entry_is_used(self):
        found, prefixes = literals()
        used = {value for value in found if re.fullmatch(r"[A-Za-z]+\.[A-Za-z]+", value)
                and value.split(".")[0] in NAMESPACES and value not in NOT_KEYS}
        self.assertEqual(sorted(used - set(texts.CATALOG["en"])), [], "代码里用了、词条里没有")
        unused = [key for key in texts.CATALOG["en"] if key not in found and key.split(".")[0] + "." not in prefixes]
        if not (SRC / "adapters").is_dir():      # 拿掉适配层后，只有它用的词条不算多余
            unused = [key for key in unused if not key.startswith("adapter.")]
        self.assertEqual(unused, [], "词条里有、代码里没用")

    def test_the_english_entries_have_no_chinese(self):
        self.assertEqual([k for k, v in texts.CATALOG["en"].items() if CJK.search(json.dumps(v, ensure_ascii=False))], [])

    def test_the_page_keeps_no_chinese_of_its_own(self):
        script = (SRC / "web" / "app.js").read_text(encoding="utf-8")
        code = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group().count("\n"), script, flags=re.S)
        lines = [re.sub(r"(?<![:'\"\\])//.*$", "", line).strip() for line in code.splitlines()]
        # 允许的几处：认用户自己写的中文的正则，剥掉简介开头的全角冒号，没有服务可问时的双语提示
        allowed = ("test(choice) ?", "function introText", "return w.replace(", "const waitLabel", "Open this through the Heimdl server",
                   "Cannot reach the server, retrying")
        self.assertEqual([line for line in lines if CJK.search(line) and not any(a in line for a in allowed)], [])
        self.assertFalse(CJK.search((SRC / "web" / "index.html").read_text(encoding="utf-8")))


def strings(value, path=""):
    """接口返回里的每个字符串。变化记录的 old / new 是库里存的原值，页面不直接显示。"""
    if isinstance(value, dict):
        for key, item in value.items():
            # status_text 页面不用，只给 agent 看，保持中文
            if key != "status_text" and not (path.endswith(".changes[]") and key in ("old", "new")):
                yield from strings(item, f"{path}.{key}")
    elif isinstance(value, list):
        for item in value:
            yield from strings(item, path + "[]")
    elif isinstance(value, str):
        yield path, value


class EnglishBoard(unittest.TestCase):
    def test_nothing_the_page_reads_is_left_in_chinese(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        clock = [1_000_000.0]
        store = Store(Path(tmp.name) / "b.db", now=lambda: clock[0], lang="en")
        url = "https://github.com/example/shop/pull/{}".format
        store.update("proxy", "Shop", intro="A made-up shop.", summary="Payments first.", links=[], tasks=[
            {"key": "pay", "title": "Pay", "sessions": ["s-run"], "prs": [url(1)], "group": "First", "stage": "review"},
            {"key": "wait", "title": "Wait", "waits_for": ["pay"], "sessions": ["s-wait"]},
            {"key": "text", "title": "Text", "waiting_on": "#1 and the owner", "sessions": ["s-done", "s-fail"]},
            {"key": "gone", "title": "Gone", "sessions": ["s-never"], "prs": [url(2), url(3)], "related": ["pay"]},
            {"key": "old", "title": "Old", "state": "paused"}, {"key": "later", "title": "Later", "state": "planned"},
            {"key": "shut", "title": "Shut", "state": "done"}, {"key": "lost", "title": "Lost", "waiting_on": "upstream checks"},
            {"key": "link", "title": "Linked", "waits_for_prs": [url(4), url(5)], "needed_for": "the release"}])
        store.report_prs("github", [{"url": url(4), "state": "closed"}, {"url": url(5), "state": "unreadable"}])
        store.claim("proxy", "boss", "Shop")
        asked = [store.ask("proxy", "Shop", f"Question {n}?", task="pay", options=["yes", "no"], session="s-run")["id"]
                 for n in range(5)]
        user = store.user
        store.answer(user, asked[1], choice="yes", note="go")
        store.answer(user, asked[2], choice="no")
        store.done("proxy", asked[2], "done as asked")
        store.done("proxy", asked[3], "not needed", withdraw=True)
        store.answer(user, asked[4], via="chat")
        store.answer("proxy", asked[4], via="chat", note="their words")
        store.message(user, "Shop", "Please check.", task="pay")
        store.inbox("boss", "Shop", session="boss")
        store.report_sessions("x", [
            {"name": "s-run", "state": "running"}, {"name": "s-wait", "state": "waiting", "question": "Which one?"},
            {"name": "s-done", "state": "done"}, {"name": "s-fail", "state": "failed"},
            {"name": "boss", "state": "done", "question": "Ship it?"}, {"name": "stray", "state": "running"}])
        facts = [{"url": url(1), "state": "open", "ci": "failed"}, {"url": url(2), "state": "merged", "ci": "passed"}]
        store.report_prs("github", facts)
        clock[0] += 60
        store.report_prs("github", [{**facts[0], "state": "merged"}, {"url": url(2), "state": "closed"}])
        store.update("proxy", "Shop", tasks=[{"key": "pay", "status": "Half way", "next": "Finish", "title": "Payment",
                                              "group": "", "waits_for": ["old"], "state": "active"}])
        store.update("proxy", "Shop", new_name="Store", summary="", intro="Still made up.")
        store.settings("page", digest_enabled=True, digest_interval=600)
        store.settings("page", digest_enabled=False, digest_interval=90)

        seen = []
        for when in (0, 3 * 3600):          # 第二遍：读数过期、问句挂久了、卡和会话都没动静
            clock[0] += when
            if when:
                store.report_sessions("x", [{"name": "s-run", "state": "running", "updated_at": clock[0] - when},
                                            {"name": "s-wait", "state": "waiting", "question": "Which one?"}])
            seen += [store.spaces(), store.space("Store"), {"changes": store.changes(0)["changes"]}]
            seen += [store.task("Store", key) for key in ("pay", "wait", "text", "gone", "shut", "link")]
        for call, error in ((lambda: store.answer(user, asked[2], choice="yes"), ValueError),
                            (lambda: store.answer(user, "d999", choice="yes"), LookupError),
                            (lambda: store.answer(user, asked[0]), ValueError),
                            (lambda: store.message(user, "Gone", "x"), LookupError)):
            with self.assertRaises(error) as caught:
                call()
            seen.append({"error": str(caught.exception.args[0])})
        self.assertRegex(store.task("Store", "pay")["messages"][0]["status_text"], "已")      # 给 agent 的状态词不随语言变
        left = sorted({(path, value) for doc in seen for path, value in strings(doc) if CJK.search(value)})
        self.assertEqual(left, [])
        kinds = {m["kind"] for doc in seen for m in doc.get("session_mismatches", [])}
        self.assertTrue(kinds, "数据没有触发任何对不上，这条检查就没查到那些话")


class DigestPrompt(unittest.TestCase):
    @unittest.skipUnless((SRC / "adapters").is_dir(), "没有适配层")
    def test_the_english_prompt_replaces_every_chinese_instruction(self):
        from adapters import digest
        for chinese, _ in digest.ENGLISH:         # 原句一改，替换就静默失效
            self.assertIn(chinese, digest.SYSTEM)
        with mock.patch.object(texts, "DEFAULT_LANG", "en"):
            self.assertNotIn("用中文", digest.system_prompt())


class Setting(unittest.TestCase):
    def test_the_server_speaks_english_unless_told_otherwise(self):
        for extra, lang, title in ([], "en", "Overview"), (["--lang", "zh"], "zh", "任务总览"):
            with self.subTest(lang=lang), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                process = subprocess.Popen([sys.executable, str(SRC / "server.py"), "--port", "0",
                                            "--db", str(Path(tmp) / "b.db"), *extra], stdout=subprocess.PIPE)
                try:
                    url = process.stdout.readline().decode("utf-8").strip().split("：", 1)[1]
                    got = json.load(urllib.request.urlopen(url + "/api/texts", timeout=10))
                finally:
                    process.terminate()
                    process.wait(10)
                    process.stdout.close()
                self.assertEqual((got["lang"], got["texts"]["ui.title"]), (lang, title))

    @unittest.skipUnless((SRC / "run.py").is_file(), "没有启动器")
    def test_the_launcher_passes_the_language_on(self):
        import run
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "run.json"
            for lang in ("zh", None):
                body = {"adapters": {"claude_code": {}, "github": {}}, **({"lang": lang} if lang else {})}
                config.write_text(json.dumps(body), encoding="utf-8")
                for name, argv in run.load(config).items():
                    self.assertEqual(argv[argv.index("--lang") + 1] if "--lang" in argv else None, lang, name)
            config.write_text(json.dumps({"lang": "fr"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                run.load(config)


if __name__ == "__main__":
    unittest.main()
