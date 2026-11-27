# CAPL 用例生成器

这是一个可直接运行的 Windows 桌面工具：导入或粘贴需求，离线生成 CAPL 测试用例草稿，并导出单条 `.can`、合并后的 `CAPL_TestModule.can` 和 CANoe Test Module 注册 XML。无需安装 Python、配置 API 或连接网络。

## 运行

直接启动 `dist/CAPL用例生成器.exe`。也可以安装 Python 3.9+ 与 `requirements.txt` 中的依赖后运行：

```powershell
python app.py
```

支持导入 TXT、Markdown、DOCX 和 XLSX 文件。结构化 Excel 会按用例编号分组并弹出用例选择器，将前置条件、执行步骤和期望结果分别导入；普通表格则作为文本导入。导入 Excel 后可直接批量生成 module，DBC 不必导入。需要信号参考时，可加载一份或多份 DBC 查看报文和信号定义；生成时会把需求中精确匹配到的信号元数据写入 CAPL 参考注释。需求建议包含用例编号、用例名称、前置条件、执行步骤和期望结果。

## 生成说明

- 工具根据用例编号、前置条件、执行步骤和期望结果生成 CAPL 草稿。
- DBC 解析包含报文 ID、信号起始位/长度、字节序、符号属性、因子、偏移、范围、单位和枚举值。
- 未能从需求本身确定的信号读写、环境操作及 PASS/FAIL 判定会保留为 TODO，不会猜测项目接口或伪造测试结论。

生成结果需由测试工程师补全并在 CANoe 中编译验证。导出的 XML 是注册示例，需根据目标 CANoe 工程整合。

## 构建

Windows 上执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

可执行文件输出到 `dist\CAPL用例生成器.exe`。



cd 'E:\Functional_testing\T1TP_20260706\T1TP_UDS Project _ICE\Code\FuncTest\CaplGenerator'
python -m pip install -r requirements.txt
python -m pip install pyinstaller
powershell -ExecutionPolicy Bypass -File .\build.ps1