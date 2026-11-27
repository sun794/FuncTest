from __future__ import annotations

import re
import sys
from tempfile import TemporaryDirectory
import zipfile
from datetime import datetime
from pathlib import Path
from tkinter import END, BooleanVar, StringVar, Tk, Toplevel, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText
from tkinter import ttk
from xml.etree import ElementTree


APP_NAME = "CAPL Testcase Generator"
MAX_REQUIREMENT_CHARS = 40000
CASE_ID_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{1,63}\b")
SECTION_LABELS = {
    "preconditions": ("前置条件", "前提条件", "precondition", "preconditions", "setup"),
    "steps": ("执行步骤", "执行动作", "测试步骤", "操作步骤", "steps", "actions", "action"),
    "expected": ("期望结果", "预期结果", "判定标准", "expected result", "expected", "assertion"),
}


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def read_text_file(path: Path) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def _write_text_compat(path: Path, text: str, encoding: str, errors: str = "strict") -> None:
    with path.open("w", encoding=encoding, errors=errors, newline="\r\n") as output:
        output.write(text)


def capl_string(value: str) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    value = value.replace("\\", "\\\\").replace('"', '\\"')
    return value


def safe_comment(value: str) -> str:
    return value.replace("*/", "* /").replace("\r", " ").replace("\n", " ")


def parse_dbc_file(path: Path) -> dict:
    try:
        import cantools
    except ImportError as exc:
        raise RuntimeError("DBC 解析组件未打包，请重新运行 build.ps1。") from exc

    file_bytes = path.read_bytes()
    encoding_used = None
    decode_error = None
    for encoding in ("utf-8-sig", "gb18030", "cp1252"):
        try:
            file_bytes.decode(encoding)
            encoding_used = encoding
            break
        except UnicodeDecodeError as exc:
            decode_error = exc
    if encoding_used is None:
        raise ValueError("无法识别 DBC 文件编码：%s" % path.name) from decode_error
    try:
        database = cantools.database.load_file(
            str(path),
            database_format="dbc",
            encoding=encoding_used,
            strict=False,
        )
    except Exception as exc:
        raise ValueError("DBC 格式解析失败：%s\n%s" % (path.name, exc)) from exc

    signals = []
    for message in database.messages:
        for signal in message.signals:
            choices = getattr(signal, "choices", None) or {}
            choice_text = ", ".join(
                "%s=%s" % (value, getattr(choice, "name", str(choice)))
                for value, choice in sorted(choices.items())
            )
            signals.append(
                {
                    "dbc_file": path.name,
                    "message": message.name,
                    "frame_id": message.frame_id,
                    "frame_id_hex": "0x%X" % message.frame_id,
                    "extended": message.is_extended_frame,
                    "message_length": message.length,
                    "senders": ", ".join(message.senders or []),
                    "signal": signal.name,
                    "start": signal.start,
                    "length": signal.length,
                    "byte_order": signal.byte_order,
                    "signed": signal.is_signed,
                    "factor": signal.scale,
                    "offset": signal.offset,
                    "minimum": signal.minimum,
                    "maximum": signal.maximum,
                    "unit": signal.unit or "",
                    "choices": choice_text,
                }
            )
    return {
        "path": path,
        "encoding": encoding_used,
        "message_count": len(database.messages),
        "signal_count": len(signals),
        "signals": signals,
    }


def match_dbc_signals(requirement_text: str, dbc_signals: list) -> list:
    tokens = {token.casefold() for token in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", requirement_text)}
    matches = []
    match_indexes = {}
    for signal in dbc_signals:
        if signal["signal"].casefold() not in tokens:
            continue
        key = (
            signal["message"],
            signal["frame_id"],
            signal["signal"],
            signal["start"],
            signal["length"],
            signal["byte_order"],
            signal["signed"],
            signal["factor"],
            signal["offset"],
            signal["minimum"],
            signal["maximum"],
            signal["unit"],
            signal["choices"],
        )
        if key in match_indexes:
            match = matches[match_indexes[key]]
            if signal["dbc_file"] not in match["dbc_sources"]:
                match["dbc_sources"].append(signal["dbc_file"])
            continue
        match = dict(signal)
        match["dbc_sources"] = [signal["dbc_file"]]
        match_indexes[key] = len(matches)
        matches.append(match)
    return matches


def parse_requirement(raw_text: str, case_id: str = "", title: str = "") -> dict:
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    content = "\n".join(lines)

    found_id = re.search(
        r"(?:用例编号|测试用例编号|case\s*id)\s*[:：]\s*([A-Za-z_][A-Za-z0-9_]*)",
        content,
        re.IGNORECASE,
    )
    if not case_id.strip() and found_id:
        case_id = found_id.group(1)
    if not case_id.strip():
        for line in lines:
            match = CASE_ID_RE.search(line)
            if match and any(char.isdigit() for char in match.group(0)):
                case_id = match.group(0)
                break
    if not case_id.strip():
        case_id = "TC_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    case_id = re.sub(r"[^A-Za-z0-9_]", "_", case_id)
    if not case_id or case_id[0].isdigit():
        case_id = "TC_" + case_id

    if not title.strip():
        found_title = re.search(
            r"(?:用例名称|测试用例名称|title)\s*[:：]\s*(.+)",
            content,
            re.IGNORECASE,
        )
        if found_title:
            title = found_title.group(1).strip()
        else:
            title = next(
                (line for line in lines if not re.match(r"^(?:用例编号|测试用例编号|case\s*id)\s*[:：]", line, re.I)),
                "CAPL 测试用例",
            )
    title = title.strip()[:160]

    sections = {"preconditions": [], "steps": [], "expected": []}
    active = None
    for line in lines:
        matched = False
        for section, labels in SECTION_LABELS.items():
            label_pattern = "|".join(re.escape(label) for label in labels)
            match = re.match(r"^\s*(?:" + label_pattern + r")\s*[:：]\s*(.*)$", line, re.I)
            if match:
                active = section
                if match.group(1).strip():
                    sections[section].append(match.group(1).strip())
                matched = True
                break
        if not matched and active:
            sections[active].append(line)

    if not any(sections.values()):
        sections["steps"] = lines or ["请填写测试需求"]
    for key in sections:
        sections[key] = "\n".join(sections[key]).strip() or "（需求未提供，待补充）"

    return {
        "case_id": case_id,
        "title": title,
        "raw_text": content,
        **sections,
    }


def generate_offline_capl(
    item: dict,
    include_requirement_comments: bool = True,
    dbc_matches: list = None,
    encoding: str = "CP936",
) -> str:
    raw_lines = item["raw_text"].splitlines() or [item["title"]]
    requirement_comment = (
        "\n".join("// " + safe_comment(line) for line in raw_lines)
        if include_requirement_comments
        else ""
    )
    dbc_comments = []
    for signal in dbc_matches or []:
        dbc_sources = ", ".join(signal.get("dbc_sources", [signal["dbc_file"]]))
        details = (
            "DBC %s | %s.%s ID=%s start=%s len=%s %s %s"
            % (
                dbc_sources,
                signal["message"],
                signal["signal"],
                signal["frame_id_hex"],
                signal["start"],
                signal["length"],
                signal["byte_order"],
                "signed" if signal["signed"] else "unsigned",
            )
        )
        physical = "factor=%s offset=%s" % (signal["factor"], signal["offset"])
        if signal["unit"]:
            physical += " unit=%s" % signal["unit"]
        if signal["minimum"] is not None or signal["maximum"] is not None:
            physical += " range=%s..%s" % (signal["minimum"], signal["maximum"])
        if signal["choices"]:
            physical += " values=%s" % signal["choices"]
        dbc_comments.append("// DBC reference: " + safe_comment(details + "; " + physical))
    sections = (
        ("1. 前置条件", item["preconditions"], "请按项目环境实现输入设置，并等待被测件稳定。"),
        ("2. 执行动作", item["steps"], "请实现实际触发动作；不要在此处假定信号已经发送。"),
        ("3. 期望结果", item["expected"], "请添加真实信号读取、超时及 PASS/FAIL 判定。"),
    )
    body = []
    for label, text, todo in sections:
        body.extend(
            [
                '  testStep("%s", "%s");' % (capl_string(label), capl_string(text)),
                "  // TODO: " + todo,
                "",
            ]
        )
    return (
        capl_encoding_header(encoding) + "\n"
        "/* Draft generated by CAPL Testcase Generator.\n"
        " * This is a scaffold, not a validated automated test. Complete all TODOs before execution.\n"
        " */\n"
        + (requirement_comment + "\n" if requirement_comment else "")
        + ("\n".join(dbc_comments) + "\n" if dbc_comments else "")
        + "\n"
        + "testcase %s()\n{\n" % item["case_id"]
        + "\n".join(body)
        + "}\n"
    )


def generate_registration_xml(item: dict) -> str:
    root = ElementTree.Element(
        "testmodule",
        {
            "title": item["title"],
            "version": "1.0",
            "xmlns": "http://www.vector-informatik.de/CANoe/TestModule/1.20",
        },
    )
    ElementTree.SubElement(
        root,
        "capltestcase",
        {"name": item["case_id"], "title": item["case_id"] + " | " + item["title"]},
    )
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def capl_encoding_header(encoding: str = "CP936") -> str:
    codepage = "65001" if encoding.upper().replace("_", "-") == "UTF-8" else "936"
    return "/*@!Encoding:%s*/" % codepage


def combine_capl_module(capl_sources: list, encoding: str = "CP936") -> str:
    encoding_header = capl_encoding_header(encoding)
    bodies = []
    for source in capl_sources:
        body = source.lstrip()
        body = re.sub(r"^/\*@!Encoding:\d+\*/", "", body, count=1).lstrip("\r\n")
        if body.strip():
            bodies.append(body.rstrip())
    return encoding_header + "\n\n" + "\n\n".join(bodies) + "\n"


def extract_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        xml_bytes = archive.read("word/document.xml")
    root = ElementTree.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs = []
    for paragraph in root.findall(".//w:p", ns):
        text = "".join(node.text or "" for node in paragraph.findall(".//w:t", ns))
        if text.strip():
            paragraphs.append(text.strip())
    return "\n".join(paragraphs)


def extract_xlsx(path: Path) -> str:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("Excel 导入组件未打包，请重新运行 build.ps1。") from exc
    workbook = load_workbook(path, read_only=True, data_only=True)
    blocks = []
    try:
        for sheet in workbook.worksheets:
            blocks.append("【工作表：%s】" % sheet.title)
            for row in sheet.iter_rows(values_only=True):
                values = [str(value).strip() for value in row if value is not None and str(value).strip()]
                if values:
                    blocks.append(" | ".join(values))
                if sum(map(len, blocks)) >= MAX_REQUIREMENT_CHARS:
                    blocks.append("（文件较大，后续内容已截断；请仅保留需要生成的用例。）")
                    break
            if sum(map(len, blocks)) >= MAX_REQUIREMENT_CHARS:
                break
    finally:
        workbook.close()
    return "\n".join(blocks)[:MAX_REQUIREMENT_CHARS]


def extract_requirement_cases(path: Path) -> list:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("Excel 导入组件未打包，请重新运行 build.ps1。") from exc

    workbook = load_workbook(path, read_only=True, data_only=True)
    cases = []
    case_id_pattern = re.compile(r"^[A-Za-z][A-Za-z0-9_]*\d[A-Za-z0-9_]*$")
    case_markers = {"测试用例", "test case", "testcase"}
    try:
        for sheet in workbook.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            starts = []
            for row_index, row in enumerate(rows):
                cells = list(row)
                marker = next(
                    (
                        str(value).strip().lower()
                        for value in cells[4:6]
                        if value is not None and str(value).strip().lower() in case_markers
                    ),
                    None,
                )
                if not marker:
                    continue
                case_id = next(
                    (
                        str(value).strip()
                        for value in cells[:2]
                        if value is not None and case_id_pattern.fullmatch(str(value).strip())
                    ),
                    "",
                )
                if case_id:
                    starts.append((row_index, case_id, cells))

            for index, (row_index, case_id, main_row) in enumerate(starts):
                end = starts[index + 1][0] if index + 1 < len(starts) else len(rows)
                title = str(main_row[3]).strip() if len(main_row) > 3 and main_row[3] else ""
                if not title:
                    title = str(main_row[2]).strip() if len(main_row) > 2 and main_row[2] else case_id
                preconditions = []
                actions = []
                expected = []
                for row in rows[row_index + 1 : end]:
                    cells = list(row)
                    label = str(cells[4]).strip().lower() if len(cells) > 4 and cells[4] else ""
                    action = str(cells[5]).strip() if len(cells) > 5 and cells[5] else ""
                    result = str(cells[7]).strip() if len(cells) > 7 and cells[7] else ""
                    if label in ("前提条件", "前提", "precondition", "preconditions"):
                        if action:
                            preconditions.append(action)
                        if result:
                            expected.append("前置状态：" + result)
                    elif label in ("测试步骤", "执行步骤", "操作步骤", "step", "test step"):
                        if action:
                            actions.append(action)
                        if result:
                            expected.append(result)
                item = {
                    "case_id": case_id,
                    "title": title[:160],
                    "preconditions": "\n".join(preconditions) or "（需求未提供，待补充）",
                    "steps": "\n".join(actions) or "（需求未提供，待补充）",
                    "expected": "\n".join(expected) or "（需求未提供，待补充）",
                    "source_sheet": sheet.title,
                    "source_row": row_index + 1,
                }
                item["raw_text"] = (
                    "用例编号：" + item["case_id"] + "\n"
                    "用例名称：" + item["title"] + "\n"
                    "前置条件：\n" + item["preconditions"] + "\n"
                    "执行步骤：\n" + item["steps"] + "\n"
                    "期望结果：\n" + item["expected"]
                )
                cases.append(item)
    finally:
        workbook.close()
    return cases


class GeneratorApp:
    def __init__(self, root: Tk):
        self.root = root
        self.root.title("CAPL 测试用例生成工具")
        self.root.geometry("1320x900")
        self.root.minsize(1080, 720)
        self.root.configure(background="#f1f3f5")
        self.requirement_path = StringVar()
        self.dbc_path_text = StringVar()
        self.dbc_summary_text = StringVar(value="尚未加载 DBC")
        self.output_dir = StringVar(value=str(Path.home() / "Documents" / "CAPL_Output"))
        self.project_name = StringVar()
        self.encoding = StringVar(value="CP936")
        self.write_xml = BooleanVar(value=True)
        self.include_requirement_comments = BooleanVar(value=True)
        self.cases = []
        self.generated = {}
        self.dbc_files = []
        self.dbc_signals = []
        self.preview_item = None
        self.status_text = StringVar(value="请选择需求文件，或在“手动需求”页粘贴一条需求。")
        self.count_text = StringVar(value="尚未加载需求")
        self._build_ui()

    def _build_ui(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("vista")
        except Exception:
            pass
        style.configure("App.TFrame", background="#f1f3f5")
        style.configure("Header.TFrame", background="#ffffff")
        style.configure("Brand.TLabel", background="#ffffff", foreground="#142331", font=("Microsoft YaHei UI", 16, "bold"))
        style.configure("Subhead.TLabel", background="#ffffff", foreground="#52616f", font=("Microsoft YaHei UI", 9))
        style.configure("Section.TLabelframe", padding=8)
        style.configure("Section.TLabelframe.Label", font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 9, "bold"), padding=(14, 6))
        style.configure("Muted.TLabel", foreground="#5d6975")

        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        header = ttk.Frame(self.root, style="Header.TFrame", padding=(18, 10))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        brand = ttk.Label(
            header,
            text="CAPL",
            background="#1769aa",
            foreground="#ffffff",
            font=("Microsoft YaHei UI", 13, "bold"),
            padding=(12, 10),
        )
        brand.grid(row=0, column=0, rowspan=2, sticky="nsw", padx=(0, 14))
        ttk.Label(header, text="CAPL 测试用例生成工具", style="Brand.TLabel").grid(
            row=0, column=1, sticky="sw"
        )
        ttk.Label(
            header,
            text="完全离线运行，无需 API；导入需求并生成 CAPL 草稿与注册 XML",
            style="Subhead.TLabel",
        ).grid(row=1, column=1, sticky="nw", pady=(3, 0))
        ttk.Label(header, textvariable=self.count_text, style="Muted.TLabel").grid(
            row=0, column=2, rowspan=2, sticky="e", padx=8
        )

        shell = ttk.Frame(self.root, style="App.TFrame", padding=(8, 8, 8, 4))
        shell.grid(row=1, column=0, sticky="nsew")
        shell.columnconfigure(0, weight=5, uniform="columns")
        shell.columnconfigure(1, weight=6, uniform="columns")
        shell.rowconfigure(0, weight=1)

        canvas = __import__("tkinter").Canvas(shell, background="#f1f3f5", highlightthickness=0)
        scrollbar = ttk.Scrollbar(shell, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, columnspan=2, sticky="nsew")
        scrollbar.grid(row=0, column=2, sticky="ns")
        content = ttk.Frame(canvas, style="App.TFrame")
        canvas_window = canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(canvas_window, width=event.width))
        canvas.bind_all("<MouseWheel>", lambda event: canvas.yview_scroll(int(-event.delta / 120), "units"))
        content.columnconfigure(0, weight=5, uniform="columns")
        content.columnconfigure(1, weight=6, uniform="columns")

        left = ttk.Frame(content, style="App.TFrame", padding=(0, 0, 4, 0))
        right = ttk.Frame(content, style="App.TFrame", padding=(4, 0, 0, 0))
        left.grid(row=0, column=0, sticky="nsew")
        right.grid(row=0, column=1, sticky="nsew")
        left.columnconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)

        self._build_input_panel(left)
        self._build_case_panel(left)
        self._build_help_panel(left)
        self._build_project_settings_panel(right)
        self._build_generation_options_panel(right)
        self._build_preview_panel(right)

        footer = ttk.Frame(self.root, style="App.TFrame", padding=(12, 6, 12, 10))
        footer.grid(row=2, column=0, sticky="ew")
        footer.columnconfigure(1, weight=1)
        ttk.Button(footer, text="加载需求", command=self.import_file).grid(row=0, column=0, padx=(0, 6))
        ttk.Button(footer, text="预览 CAPL", command=self.preview_selected).grid(row=0, column=1, sticky="w")
        ttk.Label(footer, textvariable=self.status_text, style="Muted.TLabel").grid(
            row=0, column=2, sticky="e", padx=8
        )
        ttk.Button(footer, text="生成选中用例", style="Primary.TButton", command=self.generate_selected).grid(
            row=0, column=3, padx=(6, 0)
        )
        ttk.Button(footer, text="批量生成全部", command=self.generate_all).grid(
            row=0, column=4, padx=(6, 0)
        )

    def _section(self, parent, title, row, column=0, columnspan=1):
        frame = ttk.LabelFrame(parent, text=title, style="Section.TLabelframe")
        frame.grid(row=row, column=column, columnspan=columnspan, sticky="ew", padx=4, pady=4)
        frame.columnconfigure(1, weight=1)
        return frame

    def _file_row(self, parent, label, variable, button_text, command, row):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(2, 8), pady=4)
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, sticky="ew", pady=4)
        ttk.Button(parent, text=button_text, command=command).grid(row=row, column=2, padx=(8, 2), pady=4)

    def _build_input_panel(self, parent):
        frame = self._section(parent, "输入配置", 0)
        self._file_row(frame, "需求文件", self.requirement_path, "选择", self.import_file, 0)
        self._file_row(frame, "输出目录", self.output_dir, "选择", self.choose_output_dir, 1)
        ttk.Label(frame, text="DBC 文件（可选）").grid(row=2, column=0, sticky="w", padx=(2, 8), pady=4)
        ttk.Entry(frame, textvariable=self.dbc_path_text).grid(row=2, column=1, sticky="ew", pady=4)
        ttk.Button(frame, text="选择", command=self.choose_dbc).grid(row=2, column=2, padx=(8, 2), pady=4)
        self.dbc_view_button = ttk.Button(
            frame,
            text="查看信号",
            command=self.show_dbc_signals,
            state="disabled",
        )
        self.dbc_view_button.grid(row=2, column=3, padx=(2, 0), pady=4)
        ttk.Label(
            frame,
            text="导入 Excel 即可生成；DBC 为可选，可同时加载多份。",
            style="Muted.TLabel",
        ).grid(row=3, column=0, columnspan=4, sticky="w", padx=2, pady=(3, 0))
        ttk.Label(
            frame,
            textvariable=self.dbc_summary_text,
            style="Muted.TLabel",
        ).grid(row=4, column=0, columnspan=4, sticky="w", padx=2, pady=(2, 0))

    def _build_case_panel(self, parent):
        frame = self._section(parent, "需求用例", 1)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        toolbar = ttk.Frame(frame)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        ttk.Button(toolbar, text="全选", command=self.select_all_cases).pack(side="left")
        ttk.Button(toolbar, text="清除选择", command=self.clear_case_selection).pack(side="left", padx=5)
        ttk.Label(toolbar, text="可多选；双击用例查看需求", style="Muted.TLabel").pack(side="right")
        table_frame = ttk.Frame(frame)
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        self.case_tree = ttk.Treeview(
            table_frame,
            columns=("case_id", "title"),
            show="headings",
            selectmode="extended",
            height=9,
        )
        self.case_tree.heading("case_id", text="用例编号")
        self.case_tree.heading("title", text="用例名称")
        self.case_tree.column("case_id", width=140, minwidth=110, stretch=False)
        self.case_tree.column("title", width=330, minwidth=160, stretch=True)
        yscroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.case_tree.yview)
        self.case_tree.configure(yscrollcommand=yscroll.set)
        self.case_tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        self.case_tree.bind("<<TreeviewSelect>>", self.on_case_select)
        self.case_tree.bind("<Double-Button-1>", self.on_case_select)

        tabs = ttk.Notebook(frame)
        tabs.grid(row=2, column=0, sticky="ew", pady=(7, 0))
        preview_tab = ttk.Frame(tabs, padding=4)
        manual_tab = ttk.Frame(tabs, padding=4)
        preview_tab.columnconfigure(0, weight=1)
        manual_tab.columnconfigure(0, weight=1)
        tabs.add(preview_tab, text="当前需求")
        tabs.add(manual_tab, text="手动需求")
        self.case_tabs = tabs
        self.requirement_preview = ScrolledText(preview_tab, height=7, wrap="word", state="disabled")
        self.requirement_preview.grid(row=0, column=0, sticky="ew")
        self.manual_text = ScrolledText(manual_tab, height=7, wrap="word", undo=True)
        self.manual_text.grid(row=0, column=0, sticky="ew")
        self.manual_text.insert(
            "1.0",
            "用例编号：TC_EXAMPLE_001\n"
            "用例名称：信号有效值验证\n"
            "前置条件：被测节点已上线，测试环境完成初始化\n"
            "执行步骤：触发目标功能\n"
            "期望结果：ExampleSignal=1，且在 1000 ms 内到达",
        )
        self.manual_text.bind("<KeyRelease>", lambda _event: self._update_manual_status())

    def _build_help_panel(self, parent):
        frame = self._section(parent, "说明", 2)
        notes = (
            "1. 导入 Excel 后，在用例列表中选择一条或多条用例。\n"
            "2. 前置条件、执行步骤和期望结果会按报告表格分列提取。\n"
            "3. 本工具完全离线运行，无需配置 API 或联网。\n"
            "4. 未提供的信号读写和判定逻辑会标记为 TODO，不会伪造 PASS。\n"
            "5. 生成文件需经工程师检查，并在目标 CANoe 版本中编译验证。"
        )
        ttk.Label(frame, text=notes, justify="left", wraplength=480).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=2
        )

    def _build_project_settings_panel(self, parent):
        frame = self._section(parent, "输出配置", 0)
        ttk.Label(frame, text="项目名称").grid(row=0, column=0, sticky="w", padx=2, pady=4)
        ttk.Entry(frame, textvariable=self.project_name).grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(
            frame,
            text="用于 XML 标题；留空时使用默认名称。",
            style="Muted.TLabel",
        ).grid(row=0, column=2, sticky="w", padx=(8, 2))

    def _build_generation_options_panel(self, parent):
        frame = self._section(parent, "生成选项", 1)
        ttk.Checkbutton(
            frame,
            text="生成 CANoe Test Module 注册 XML",
            variable=self.write_xml,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=2, pady=3)
        ttk.Checkbutton(
            frame,
            text="在 CAPL 文件中保留原始需求注释",
            variable=self.include_requirement_comments,
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=2, pady=3)
        ttk.Label(frame, text="CAPL 文件编码").grid(row=2, column=0, sticky="w", padx=2, pady=4)
        ttk.Combobox(
            frame,
            textvariable=self.encoding,
            values=("CP936", "UTF-8"),
            state="readonly",
            width=16,
        ).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(
            frame,
            text="同时输出单条 .can 和合并 module；XML 可选。",
            style="Muted.TLabel",
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=2, pady=(4, 0))

    def _build_preview_panel(self, parent):
        frame = self._section(parent, "CAPL 预览", 2)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.output_text = ScrolledText(frame, wrap="none", height=15, undo=True)
        self.output_text.grid(row=0, column=0, sticky="nsew")

    def import_file(self):
        selected = filedialog.askopenfilename(
            title="导入需求文件",
            filetypes=[
                ("需求文档", "*.txt *.md *.docx *.xlsx"),
                ("所有文件", "*.*"),
            ],
        )
        if not selected:
            return
        self.load_requirement_file(Path(selected))

    def load_requirement_file(self, path: Path):
        self.requirement_path.set(str(path))
        try:
            suffix = path.suffix.lower()
            if suffix in (".txt", ".md"):
                text = read_text_file(path)
            elif suffix == ".docx":
                text = extract_docx(path)
            elif suffix == ".xlsx":
                cases = extract_requirement_cases(path)
                if cases:
                    self.cases = cases
                    self._populate_case_tree()
                    self.case_tabs.select(0)
                    first = self.case_tree.get_children()
                    if first:
                        self.case_tree.selection_set(first[0])
                        self.case_tree.focus(first[0])
                        self.on_case_select()
                    self.count_text.set("已识别 %d 条用例" % len(cases))
                    self.status_text.set("已加载 %s，请选择用例后预览或生成。" % path.name)
                    return
                text = extract_xlsx(path)
            else:
                raise ValueError("暂不支持此文件格式。")
            self.cases = [parse_requirement(text[:MAX_REQUIREMENT_CHARS])]
            self._populate_case_tree()
            self.case_tabs.select(0)
            children = self.case_tree.get_children()
            if children:
                self.case_tree.selection_set(children[0])
                self.on_case_select()
            self.manual_text.delete("1.0", END)
            self.manual_text.insert("1.0", text[:MAX_REQUIREMENT_CHARS])
            self.count_text.set("已加载 1 条需求")
            self.status_text.set("已导入 %s；请检查需求解析结果。" % path.name)
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc))

    def _populate_case_tree(self):
        self.case_tree.delete(*self.case_tree.get_children())
        for index, item in enumerate(self.cases):
            self.case_tree.insert("", END, iid=str(index), values=(item["case_id"], item["title"]))
        self.generated.clear()
        self.output_text.delete("1.0", END)

    def select_all_cases(self):
        self.case_tree.selection_set(self.case_tree.get_children())

    def clear_case_selection(self):
        self.case_tree.selection_remove(self.case_tree.selection())

    def _selected_items(self):
        if self.case_tabs.index("current") == 1:
            raw = self.manual_text.get("1.0", END).strip()
            return [parse_requirement(raw)] if raw else []
        selected = self.case_tree.selection()
        if selected:
            return [self.cases[int(iid)] for iid in selected]
        return []

    def on_case_select(self, _event=None):
        selected = self.case_tree.selection()
        if not selected:
            return
        item = self.cases[int(selected[0])]
        self.requirement_preview.configure(state="normal")
        self.requirement_preview.delete("1.0", END)
        self.requirement_preview.insert("1.0", item["raw_text"])
        self.requirement_preview.configure(state="disabled")
        self.manual_text.delete("1.0", END)
        self.manual_text.insert("1.0", item["raw_text"])
        if item["case_id"] in self.generated:
            self.output_text.delete("1.0", END)
            self.output_text.insert("1.0", self.generated[item["case_id"]])
        self.status_text.set("当前选择：%s | %s" % (item["case_id"], item["title"]))

    def _update_manual_status(self):
        if self.case_tabs.index("current") == 1:
            item = parse_requirement(self.manual_text.get("1.0", END).strip())
            self.count_text.set("手动需求：%s" % item["case_id"])

    def choose_output_dir(self):
        selected = filedialog.askdirectory(title="选择 CAPL 输出目录")
        if selected:
            self.output_dir.set(selected)

    def choose_dbc(self):
        selected = filedialog.askopenfilenames(
            title="选择 DBC 文件",
            filetypes=[("DBC 数据库", "*.dbc"), ("所有文件", "*.*")],
        )
        if not selected:
            return
        try:
            databases = [parse_dbc_file(Path(name)) for name in selected]
        except Exception as exc:
            messagebox.showerror("DBC 解析失败", str(exc))
            return
        self.dbc_files = databases
        self.dbc_signals = [
            signal
            for database in databases
            for signal in database["signals"]
        ]
        self.dbc_path_text.set("; ".join(database["path"].name for database in databases))
        message_count = sum(database["message_count"] for database in databases)
        self.dbc_summary_text.set(
            "已解析 %d 份 DBC：%d 个报文，%d 个信号"
            % (len(databases), message_count, len(self.dbc_signals))
        )
        self.dbc_view_button.configure(state="normal")
        self.status_text.set("DBC 已加载，可查看信号或生成匹配的 CAPL 参考注释。")

    def show_dbc_signals(self):
        if not self.dbc_signals:
            messagebox.showinfo("DBC 信号", "请先选择并解析 DBC 文件。")
            return

        window = Toplevel(self.root)
        window.title("DBC 报文与信号")
        window.geometry("1180x650")
        window.minsize(850, 420)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)

        search_var = StringVar()
        ttk.Label(window, text="搜索信号、报文或 DBC 文件").grid(
            row=0, column=0, sticky="w", padx=10, pady=(10, 4)
        )
        search = ttk.Entry(window, textvariable=search_var)
        search.grid(row=0, column=0, sticky="ew", padx=(190, 10), pady=(10, 4))
        result_text = StringVar()
        ttk.Label(window, textvariable=result_text, style="Muted.TLabel").grid(
            row=2, column=0, sticky="w", padx=10, pady=(4, 8)
        )

        columns = (
            "file", "message", "frame_id", "signal", "start", "length",
            "byte_order", "signed", "factor", "offset", "range", "unit", "choices",
        )
        table_frame = ttk.Frame(window)
        table_frame.grid(row=1, column=0, sticky="nsew", padx=10)
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        tree = ttk.Treeview(table_frame, columns=columns, show="headings")
        headings = {
            "file": ("DBC 文件", 190),
            "message": ("报文", 150),
            "frame_id": ("ID", 75),
            "signal": ("信号", 190),
            "start": ("起始位", 65),
            "length": ("位长", 55),
            "byte_order": ("字节序", 105),
            "signed": ("有符号", 60),
            "factor": ("因子", 65),
            "offset": ("偏移", 65),
            "range": ("物理范围", 110),
            "unit": ("单位", 70),
            "choices": ("枚举值", 270),
        }
        for column, (label, width) in headings.items():
            tree.heading(column, text=label)
            tree.column(column, width=width, minwidth=45, stretch=column in ("file", "message", "signal", "choices"))
        yscroll = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        xscroll = ttk.Scrollbar(table_frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")

        max_rows = 1500

        def render_signal_rows(*_args):
            query = search_var.get().strip().casefold()
            if query:
                rows = [
                    row for row in self.dbc_signals
                    if query in " ".join(
                        str(row[key])
                        for key in (
                            "dbc_file", "message", "frame_id_hex", "signal",
                            "unit", "choices", "minimum", "maximum",
                        )
                    ).casefold()
                ]
            else:
                rows = self.dbc_signals
            visible = rows[:max_rows]
            tree.delete(*tree.get_children())
            for index, row in enumerate(visible):
                tree.insert(
                    "",
                    END,
                    iid=str(index),
                    values=(
                        row["dbc_file"],
                        row["message"],
                        row["frame_id_hex"],
                        row["signal"],
                        row["start"],
                        row["length"],
                        row["byte_order"],
                        "是" if row["signed"] else "否",
                        row["factor"],
                        row["offset"],
                        "%s..%s" % (row["minimum"], row["maximum"]),
                        row["unit"],
                        row["choices"][:240],
                    ),
                )
            suffix = "；列表最多显示 %d 项" % max_rows if len(rows) > max_rows else ""
            result_text.set("匹配 %d 个信号，当前显示 %d 个%s" % (len(rows), len(visible), suffix))

        search_var.trace_add("write", render_signal_rows)
        render_signal_rows()

    def _generate_item(self, item):
        matched_signals = match_dbc_signals(item["raw_text"], self.dbc_signals)
        return generate_offline_capl(
            item,
            self.include_requirement_comments.get(),
            matched_signals,
            encoding=self.encoding.get(),
        )

    def preview_selected(self):
        items = self._selected_items()
        if not items:
            messagebox.showwarning("缺少需求", "请导入用例或填写手动需求。")
            return
        item = items[0]
        try:
            capl = self._generate_item(item)
        except Exception as exc:
            messagebox.showerror("生成失败", str(exc))
            return
        self.preview_item = item
        self.generated[item["case_id"]] = capl
        self.output_text.delete("1.0", END)
        self.output_text.insert("1.0", capl)
        match_count = len(match_dbc_signals(item["raw_text"], self.dbc_signals))
        self.status_text.set(
            "预览已生成：%s；匹配 DBC 信号 %d 个，尚未写入文件。"
            % (item["case_id"], match_count)
        )

    def generate_selected(self):
        self._generate_and_save(self._selected_items())

    def generate_all(self):
        self._generate_and_save(self.cases or self._selected_items())

    def _generate_and_save(self, items):
        if not items:
            messagebox.showwarning("缺少用例", "请先导入 Excel 用例或填写手动需求。")
            return
        output = Path(self.output_dir.get().strip())
        if not self.output_dir.get().strip():
            messagebox.showwarning("缺少输出目录", "请先选择输出目录。")
            return
        try:
            seen_ids = set()
            duplicate_ids = []
            for item in items:
                if item["case_id"] in seen_ids:
                    duplicate_ids.append(item["case_id"])
                seen_ids.add(item["case_id"])
            if duplicate_ids:
                raise ValueError("用例编号重复，无法合并 CAPL module：%s" % ", ".join(sorted(set(duplicate_ids))))
            output.mkdir(parents=True, exist_ok=True)
            written = []
            capl_sources = []
            codec = "utf-8" if self.encoding.get() == "UTF-8" else "cp936"
            for item in items:
                capl = self._generate_item(item)
                self.generated[item["case_id"]] = capl
                capl_sources.append(capl)
                can_path = output / (item["case_id"] + ".can")
                _write_text_compat(can_path, capl + "\n", codec)
                written.append(can_path)
            module_path = output / "CAPL_TestModule.can"
            _write_text_compat(
                module_path,
                combine_capl_module(capl_sources, self.encoding.get()),
                codec,
            )
            written.append(module_path)
            if self.write_xml.get():
                root = ElementTree.Element(
                    "testmodule",
                    {
                        "title": self.project_name.get().strip() or "CAPL 功能测试用例",
                        "version": "1.0",
                        "xmlns": "http://www.vector-informatik.de/CANoe/TestModule/1.20",
                    },
                )
                for item in items:
                    ElementTree.SubElement(
                        root,
                        "capltestcase",
                        {
                            "name": item["case_id"],
                            "title": item["case_id"] + " | " + item["title"],
                        },
                    )
                xml_path = output / "CAPL_TestModule.xml"
                _write_text_compat(
                    xml_path,
                    ElementTree.tostring(root, encoding="unicode", xml_declaration=True),
                    "utf-8",
                )
                written.append(xml_path)
            self.output_text.delete("1.0", END)
            self.output_text.insert("1.0", self.generated[items[-1]["case_id"]])
            self.status_text.set("生成完成：写入 %d 项到 %s" % (len(written), output))
            messagebox.showinfo(
                "生成完成",
                "生成用例：%d 条\n输出目录：%s\n\n请检查 CAPL 中的 TODO，并在 CANoe 中编译验证。"
                % (len(items), output),
            )
        except Exception as exc:
            messagebox.showerror("生成失败", str(exc))


def main():
    if "--self-test" in sys.argv:
        item = parse_requirement(
            "用例编号：TC_SMOKE_001\n"
            "用例名称：打包冒烟测试\n"
            "前置条件：测试节点已启动\n"
            "执行步骤：触发测试动作\n"
            "期望结果：SmokeSignal=1"
        )
        capl = generate_offline_capl(item)
        module = combine_capl_module([capl, capl.replace("TC_SMOKE_001", "TC_SMOKE_002")])
        xml = generate_registration_xml(item)
        if (
            "testcase TC_SMOKE_001()" not in capl
            or "TODO" not in capl
            or module.count("/*@!Encoding:936*/") != 1
            or "testcase TC_SMOKE_002()" not in module
        ):
            raise SystemExit(1)
        ElementTree.fromstring(xml)
        from openpyxl import Workbook

        with TemporaryDirectory() as directory:
            workbook = Workbook()
            workbook.active.append(["Case ID", "Expected"])
            workbook.active.append(["TC_SMOKE_001", "SmokeSignal=1"])
            sample = Path(directory) / "smoke.xlsx"
            workbook.save(sample)
            workbook.close()
            if "SmokeSignal=1" not in extract_xlsx(sample):
                raise SystemExit(1)
            dbc_sample = Path(directory) / "smoke.dbc"
            dbc_sample.write_text(
                'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\n'
                'BO_ 256 SmokeMessage: 8 ECU\n'
                ' SG_ SmokeSignal : 0|8@1+ (1,0) [0|255] "" ECU\n',
                encoding="utf-8",
            )
            parsed_dbc = parse_dbc_file(dbc_sample)
            if parsed_dbc["signal_count"] != 1 or parsed_dbc["signals"][0]["signal"] != "SmokeSignal":
                raise SystemExit(1)
        return
    root = Tk()
    try:
        ttk.Style(root).theme_use("vista")
    except Exception:
        pass
    GeneratorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
