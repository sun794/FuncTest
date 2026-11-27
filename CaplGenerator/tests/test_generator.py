import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app import (
    extract_requirement_cases,
    extract_xlsx,
    combine_capl_module,
    generate_offline_capl,
    generate_registration_xml,
    match_dbc_signals,
    parse_dbc_file,
    parse_requirement,
    _write_text_compat,
)


class RequirementTests(unittest.TestCase):
    def test_writes_crlf_text_with_python39_compatible_api(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.can"
            _write_text_compat(path, "line one\nline two\n", "utf-8")
            self.assertEqual(path.read_bytes(), b"line one\r\nline two\r\n")

    def test_parses_sections_and_identifier(self):
        item = parse_requirement(
            "用例编号：BSD_01030009\n"
            "用例名称：系统自检\n"
            "前置条件：IGN ON\n"
            "执行步骤：开启功能\n"
            "期望结果：RLCR_1_SysSt=1"
        )
        self.assertEqual(item["case_id"], "BSD_01030009")
        self.assertEqual(item["title"], "系统自检")
        self.assertEqual(item["preconditions"], "IGN ON")
        self.assertEqual(item["steps"], "开启功能")
        self.assertEqual(item["expected"], "RLCR_1_SysSt=1")

    def test_offline_output_is_draft_without_pass_assertion(self):
        item = parse_requirement("前置条件：点火开启\n执行动作：触发\n期望结果：SignalA=1")
        capl = generate_offline_capl(item)
        self.assertIn("testcase %s()" % item["case_id"], capl)
        self.assertIn("TODO", capl)
        self.assertIn("// 前置条件：点火开启", capl)
        self.assertNotIn("testStepPass", capl)
        self.assertNotIn("testStepFail", capl)

    def test_offline_output_can_omit_requirement_comments(self):
        item = parse_requirement("前置条件：点火开启\n执行动作：触发\n期望结果：SignalA=1")
        capl = generate_offline_capl(item, include_requirement_comments=False)
        self.assertNotIn("// 前置条件：点火开启", capl)
        self.assertIn("testcase %s()" % item["case_id"], capl)

    def test_parses_dbc_and_adds_matching_signal_references(self):
        dbc_text = (
            'VERSION ""\n'
            "NS_ :\n"
            "BS_:\n"
            "BU_: ECU\n"
            "BO_ 256 ExampleMessage: 8 ECU\n"
            ' SG_ ExampleSignal : 0|8@1+ (0.5,1) [0|127.5] "km/h" ECU\n'
            'VAL_ 256 ExampleSignal 0 "Off" 1 "On";\n'
            'CM_ SG_ 256 ExampleSignal "中文信号";\n'
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.dbc"
            path.write_bytes(dbc_text.encode("gb18030"))
            database = parse_dbc_file(path)

        self.assertEqual(database["encoding"], "gb18030")
        self.assertEqual(database["message_count"], 1)
        self.assertEqual(database["signal_count"], 1)
        signal = database["signals"][0]
        self.assertEqual(signal["message"], "ExampleMessage")
        self.assertEqual(signal["signal"], "ExampleSignal")
        self.assertEqual(signal["frame_id_hex"], "0x100")
        self.assertEqual(signal["length"], 8)
        self.assertEqual(signal["factor"], 0.5)
        self.assertIn("0=Off", signal["choices"])

        item = parse_requirement("期望结果：ExampleSignal=1")
        matches = match_dbc_signals(item["raw_text"], database["signals"])
        capl = generate_offline_capl(item, dbc_matches=matches)
        self.assertEqual(len(matches), 1)
        self.assertIn("ExampleMessage.ExampleSignal", capl)
        self.assertIn("ID=0x100", capl)
        self.assertIn("values=0=Off, 1=On", capl)

    def test_xml_escapes_title(self):
        item = parse_requirement("用例名称：A & B\n执行步骤：触发")
        xml = generate_registration_xml(item)
        self.assertIn("A &amp; B", xml)
        self.assertIn(item["case_id"], xml)

    def test_combines_cases_into_one_capl_module(self):
        first = generate_offline_capl(parse_requirement("执行步骤：动作一", case_id="TC_MODULE_001"))
        second = generate_offline_capl(parse_requirement("执行步骤：动作二", case_id="TC_MODULE_002"))
        module = combine_capl_module([first, second])
        self.assertEqual(module.count("/*@!Encoding:936*/"), 1)
        self.assertIn("testcase TC_MODULE_001()", module)
        self.assertIn("testcase TC_MODULE_002()", module)

    def test_selected_encoding_is_written_to_capl_header(self):
        item = parse_requirement("期望结果：信号正常", case_id="TC_ENCODING_001")
        cp936_source = generate_offline_capl(item, encoding="CP936")
        utf8_source = generate_offline_capl(item, encoding="UTF-8")

        self.assertTrue(cp936_source.startswith("/*@!Encoding:936*/"))
        self.assertTrue(utf8_source.startswith("/*@!Encoding:65001*/"))
        self.assertTrue(
            combine_capl_module([utf8_source], encoding="UTF-8").startswith(
                "/*@!Encoding:65001*/"
            )
        )

    def test_case_identifier_is_capl_safe(self):
        item = parse_requirement("执行步骤：触发", case_id="用例 01")
        self.assertEqual(item["case_id"], "___01")

    def test_imports_excel_cells(self):
        from openpyxl import Workbook

        with TemporaryDirectory() as directory:
            path = Path(directory) / "requirements.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["Case ID", "Expected"])
            sheet.append(["TC_EXCEL_001", "SignalA=1"])
            workbook.save(path)
            text = extract_xlsx(path)
        self.assertIn("TC_EXCEL_001", text)
        self.assertIn("SignalA=1", text)

    def test_extracts_case_groups_from_report_layout(self):
        from openpyxl import Workbook

        with TemporaryDirectory() as directory:
            path = Path(directory) / "report.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["TC_EXCEL_001", None, "REQ-1", "系统状态检查", "测试用例"])
            sheet.append([None, None, None, None, "前提条件", "IGN-OFF", None, "系统关闭"])
            sheet.append([None, None, None, None, "测试步骤", "切换至 IGN-ON", None, "SystemState=1"])
            sheet.append([None, "TC_EXCEL_002", "REQ-2", "开关检查", "测试用例"])
            sheet.append([None, None, None, None, "测试步骤", "打开 BSD", None, "BSD 开关反馈为 ON"])
            workbook.save(path)
            workbook.close()
            cases = extract_requirement_cases(path)

        self.assertEqual(len(cases), 2)
        self.assertEqual(cases[0]["case_id"], "TC_EXCEL_001")
        self.assertEqual(cases[0]["preconditions"], "IGN-OFF")
        self.assertEqual(cases[0]["steps"], "切换至 IGN-ON")
        self.assertIn("SystemState=1", cases[0]["expected"])
        self.assertEqual(cases[1]["case_id"], "TC_EXCEL_002")


if __name__ == "__main__":
    unittest.main()
