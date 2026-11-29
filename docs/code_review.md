# Z-Lang 代码审查报告

审查对象：`E:\Git\Z-Lang`，提交 `d6f8552`（bootstrap compiler for RISC-V RV32I）。
审查范围：全部 17 个 Python 文件（约 3.0k 行），以及 `docs/language.md`、`README.md`、CI 配置。
审查方式：逐文件通读 + 流水线各阶段的行为探测 + 与 `docs/language.md` 的逐条对照 + 自举闭环输出比对。

---

## 1. 总体结论

代码质量整体在"教学级编译器"这一档里属于**上游**：分层清晰、每层职责单一、错误信息带位置、代码生成不使用 M 扩展、自举闭环用"输出逐字符比对"这种最强约束把两级实现钉在一起。测试对语言的各种拒绝行为（注释、位运算、链式赋值、悬垂 else、槽位上溢）覆盖得相当细。

主要问题不在实现，而在**契约的重复表述**：同一份知识（关键字个数、槽位上限、栈帧大小、符号种类、参数上限、转义表）在代码里出现两次以上，或在代码与文档之间出现分叉。这类问题在自举项目里代价很高，因为"两份实现必须逐字节一致"这一约束会把任何一处口头约定的漂移放大成难查的自举失败。

统计：本次共记录 **21 项**问题，其中 A 类（缺陷/健壮性）7 项，B 类（代码与文档不一致）3 项，C 类（设计/可维护性）11 项。

---

## 2. A 类：缺陷与健壮性

### A1 `link_object` 允许 `draft=None`，会变成 `subprocess` 的 `TypeError`

`zlang/driver.py::link_object` 的签名是 `draft=None`，实现直接把 `draft` 拼进命令行。`build_program` 会兜底生成 `zlang.ld`，但任何直接调用 `link_object` 的地方（`tools/bootstrap_loop.py`、`tools/check_bootstrap.py` 都有）一旦漏传 `draft`，得到的不是 `ZLangError`，而是 `TypeError: expected str, bytes or os.PathLike object, not NoneType`。同一族的还有 `assemble_source`/`objcopy_binary` 的可选参数——那几个有默认值兜底，只有 `draft` 没有。建议把 `draft` 改成必需参数，或默认 `default_linker_script(os.path.dirname(object_path))`。

### A2 `run_binary` 不校验 `EMULATOR` 是否存在

`zlang/driver.py::run_binary` 直接 `subprocess.run([EMULATOR, ...])`。模拟器路径来自硬编码 Windows 绝对路径 + 环境变量，换机器时最可能的失败形态是 `FileNotFoundError` 带着 Python traceback 冒出来，而不是一句 `required tool 'rv32emu' was not found`。而同一个文件里的 `require_tool` 已经有现成的友好做法，`run_binary` 没用上。另外 `run_binary` 默认不传 `--max-steps`，需要大指令预算的程序会撞上模拟器默认上限。

### A3 字符串转义 `\a` 与 `\v` 很可能不是汇编器认可的转义

`zlang/lexer.py::ESCAPE_TABLE` 收录了 `a`(0x07) 与 `v`(0x0b)，`docs/language.md` §2 也把它们列为支持的转义。但 `scan_string` **故意不去解码**，而是把反斜杠原样保留，交给 `.asciz` 解释；GNU `as` 的字符串转义只保证 `\b \f \n \r \t \ooo \xhh \\ \"`，`\a` 与 `\v` 不在其中（通常会得到 `unknown escape sequence` 警告并退化成字母 `a`/`v`）。

- 影响：`print("\v")` 打印出 `v` 而不是 0x0B。
- 建议：字符串侧改为按 `ESCAPE_TABLE` 解码后重新以八进制（`\007`、`\013`）或 `\xhh` 形式输出，字符侧保持不变。
- 说明：本机没有 RISC-V 工具链，此项**未经汇编器实测**，请以 `riscv32-unknown-elf-as` 复核后再改。

### A4 `element_size` 与 `is_text_expression` 的判定能力不对等

`zlang/codegen.py` 里两个函数都在回答"这个表达式是字节语义吗"：

- `element_size` 会识别 `Call`，用 `signature.return_byte` 决定 1 字节还是 4 字节步进；
- `is_text_expression` **不识别** `Call`，`print(f())`（`f` 返回 `byte`）按整数打印。

按 `docs/language.md` §7 的措辞（"字符串字面量与 `byte` 型变量按 NUL 结尾字符串输出；其余表达式按整数"），当前行为是符合规范的，所以这不是 bug，而是一处**容易被误认为 bug 的不对称**。要么在两处加注释说明这是规范选择，要么统一成"凡是 `byte` 静态类型都按字符串"，并同步改文档。

### A5 `CodeGenerator` 对"未解析"节点没有防御

`element_size`、`is_text_expression`、`emit_identifier_load`、`emit_assignment` 都假定 `node.symbol`/`node.signature` 已被 `resolve` 填好。若有人（例如测试或工具脚本）直接 `generate(parse(src))`，抛的是 `AttributeError`，而不是"请先做语义分析"。已有文件头注释说明这个契约，但缺一条 `assert symbol is not None` 或把入口改成 `generate(program)` 内部强制 `resolve`。

### A6 `compile_file(check=True)` 与 `build_program` 的汇编步骤重复

`compile_file` 的 `check` 默认 `True`，会在写 `.s` 之后立刻汇编一份 `.o`；而 `build_program` 调用时传 `check=False`，随后自己再汇编一次。功能正确，但默认参数对**直接调用 `compile_file` 的人**会产出意料之外的 `.o`。建议把 `check` 默认改为 `False`，或干脆去掉这个参数由调用方决定。

### A7 `tools/gen_runtime_part.py` 有三处工程隐患

1. 全部逻辑写在模块级，`import` 即写文件；
2. `sys.path.insert(0, ".")` 与 `open("src/parts/07_runtime.z", "w")` 都依赖当前工作目录（必须在仓库根目录运行）；
3. 用 `assert` 做"分片数不超过 20 个槽"的关键校验，`python -O` 下会静默失效。

同样的正确性校验值得用 `if ...: raise SystemExit(...)`。为保持行为不变，本次**没有**重构，仅在文件头补了说明。

---

## 3. B 类：代码与文档不一致

### B1 栈帧大小与槽位上限对不上

| 项目 | `docs/language.md` §8 | 实现 |
| --- | --- | --- |
| 栈帧 | 固定 256 字节 | `codegen.FRAME_SIZE = 1024` |
| 局部槽上限 | 64 | `semantic.LOCAL_SLOT_LIMIT = 200` |

按实现，200 个槽需要 800 字节，早已超过文档写的 256 字节。文档明显是旧版，但因为它同时是"语言规范"，会误导后续改动（例如有人按 256 去算最大嵌套深度）。建议把文档改成实现值，并说明 `FRAME_SIZE` 的推导（`LOCAL_SLOT_LIMIT * 4` 向上取整留余量）。

### B2 关键字个数写错

`docs/language.md` §1 与 §2 都写"十一种关键字"，实际 `lexer.KEYWORDS` 有 12 个（`int byte if else while return break continue print putc getc exit`），`test_zlang.py::test_keywords` 也断言 12。

### B3 README 未提及 `docs/code_review.md` 之外的工具与约束

`README.md` 的目录结构一节没有列出 `tools/check_bootstrap.py` 之外新增的说明性文件；"环境要求"一节也没说明 `ZLANG_EMULATOR` 默认值是 Windows 绝对路径。属于文档滞后，优先级低。

---

## 4. C 类：设计与可维护性

### C1 同一份知识存在多处副本

| 知识 | 出现位置 | 风险 |
| --- | --- | --- |
| 参数上限 8 | `parser.MAX_PARAMS`、`codegen.ARGUMENT_REGISTERS` | 改一处不同步就静默截断 |
| 符号种类 | `semantic.SYMBOL_*`、`codegen.SYMBOL_GLOBAL` | 常量漂移导致全局/局部混淆 |
| 模拟器路径 | `driver.EMULATOR`、`bootstrap_loop.EMULATOR`、`check_bootstrap.EMULATOR` | 三处硬编码 `D:\Code\...` |
| 工具链路径 | `driver.TOOLCHAIN_BIN`（默认值硬编码 Windows 路径） | 换平台即失效 |
| 算术常量 | `parser` 里的 `2147483647` / `-2147483648` / `2097152` | 魔法数，已在本次改动中提为具名常量 |

建议：把符号种类、参数上限收敛到单一模块（例如 `zlang/contract.py`），`codegen` 从那里导入；模拟器/工具链路径统一走 `driver`。

### C2 `Token.kind` 用裸字符串

`"op"`、`"ident"`、`"number"`、`"keyword"`、`"char"`、`"string"`、`"eof"` 散落在 `lexer`、`parser`、`cli` 三处，拼错不会有任何提示。建议改成 `enum.Enum` 或至少模块级常量。这不会影响 Z-Lang 侧的自举（那边是独立实现），属于纯 Python 侧的改善。

### C3 `Function.locals` / `Function.temp_count` 是死字段

`zlang/ast.py::Function` 的 `locals` 与 `temp_count` 从未被读写（槽位分配完全在 `semantic.Resolver` 内用 `slot_count` 完成）。保留它们会让读者以为存在"函数级局部表"。本次已在 docstring 里标注"保留字段、当前恒为空"，建议后续直接删除。

### C4 未使用的模块级常量

- `lexer.INLINE_ESCAPES`：从未使用；
- `parser.COMPARISON_OPERATORS`：从未使用（`parse_relational` 用的是字面量元组）；
- `tools/check_bootstrap.py`：`compile_source`、`run_binary`、`tool_path` 三个 import 未使用。

### C5 两套测试文件高度重复

`test_zlang.py` 与 `tests/test_frontend.py` 的 lexer/parser/semantic/codegen 断言几乎一一对应，且 `tests/test_frontend.py::ProgramTests` 与 `test_zlang.py::ProgramTest` 做同一件事。两者各自维护 `ensure`/`assemble_and_link`/`emulator_run` 之类的重复脚手架。建议保留 `tests/test_frontend.py` 作为快速回路，把 `test_zlang.py` 收敛成"CI 权威集"（差异部分 + 自举）。

### C6 自举测试重复构建 stage2

`BootstrapTest.test_stage_two_compiles_fib` 与 `test_stage_two_binary_matches_expected_output` 都会调用 `assemble_and_link(..., "zcc2")`，每次都要跑一遍 `as`/`ld`/`objcopy`。在 CI 上这是纯浪费。建议把 stage2 的构建提到 `setUpClass` 里缓存。

### C7 `Slot` 分配是 O(n) 线性查找

`Resolver.lookup` 与 `declare` 都线性扫描 `scope`。上限 200 让它不至于出事，但语言若有更深嵌套会变成 O(n²)。属于设计取舍，记录备查。

### C8 `parse_statement` 把孤立 `;` 变成一个空 `Block`

`int main() { ; }` 里那个分号会被解析成 `ast.Block([])`，渲染 AST 时表现为莫名的空块。语义上无害，但 AST 形状不直观。建议引入显式的 `EmptyStmt` 节点或直接跳过。

### C9 CLI 的 `-o` 与 `--build-dir` 同时给出时静默忽略 `-o`

`zlang/cli.py` 里 `if arguments.assembly_only or (arguments.output and not arguments.build_dir)`：两者都给时走构建路径，`-o` 被无声丢弃。建议 `argparse` 用互斥组，或至少打一行警告。

### C10 `ZLangError` 有两套消息格式

`__init__` 里拼 `"path: message at line L column C"`，`render()` 里又拼 `"path:L:C: message"`。同一类信息两处维护，改格式容易只改一处。建议 `__init__` 只存字段，`__str__` 委托给 `render()`。

### C11 缺少静态检查与工程配置

仓库没有 `pyproject.toml`/`setup.cfg`/`mypy.ini`/`ruff.toml`，CI 只跑 `python test_zlang.py`。这意味着本次补上的注解与 docstring 没有任何东西来守护，很容易随时间退化。

建议最小配置：

```toml
[tool.mypy]
python_version = "3.8"
ignore_missing_imports = true

[tool.ruff]
line-length = 100
```

并在 CI 里加 `mypy zlang tools` 与 `ruff check .`，再配一个 docstring 覆盖率检查（Google 风格可用 `pydocstyle --convention=google`）。

---

## 5. 观察到的良好实践（值得保持）

1. **自举一致性用逐字符比对来守**（`tools/bootstrap_loop.py` 第 3、5 步），比"两边都能跑通"强得多。
2. **零注释语法**的设计让词法分析器无需前瞻状态，`scan_operator` 里对 `//`、`/*`、`&`、`|` 的显式拒绝还顺带给出了"应该用什么"的提示。
3. **槽位按作用域回收**（`resolve_block` 里 `slot_count = saved_slots`），同级块复用槽位，天然限制帧大小。
4. **无 M 扩展**的乘除法用移位加/恢复除法实现，且 `test_no_m_extension` 用助记符黑名单真正把它钉住了。
5. **错误信息一致**：所有阶段最终都抛 `ZLangError` 并带 `line:column`，CLI 统一 `render()`。
6. 运行时的输出缓冲（4096 字节批写）与 `exit` 时的 flush，考虑到了 `getc`/`print` 混用时的行为。

---

## 6. 本次已完成的改动

对全部 17 个 Python 文件补齐：模块/类/函数 docstring（Google 风格，含 `Args:`/`Returns:`/`Raises:`）、完整的参数与返回值类型注解、解释"为什么"的行内注释。行为**未改变**，依据如下。

- `test_zlang.py`：改动前后都是 36 个测试、29 通过、7 个因缺少 RISC-V 工具链报错。
- `tests/test_frontend.py`：改动前后都是 27 通过、5 个工具链错误、1 个工具链断言失败。
- 代码生成：对 `tests/programs/*.z` 六个样例 + `src/zcc.z`，改动前后生成的汇编**逐字节相同**（7/7 identical）。
- 自举相关：`tools/build_source.py` 重新生成的 `src/zcc.z`、`tools/gen_runtime_part.py` 重新生成的 `src/parts/07_runtime.z` 与仓库内的文件逐字节相同（`git status` 无这两个文件的改动）。
- `driver.LINKER_SCRIPT` 改动前后逐字节相同。
- 临时校验脚本确认：17 个文件的每个函数都有完整注解、都有 docstring、`Args:`/`Returns:` 与签名匹配；`zlang` 包内所有模块级注解都能被 `typing.get_type_hints` 成功求值（0 项问题）。

`zlang/runtime.py` 因为内嵌汇编必须逐字节稳定，只用脚本做了"仅改 Python 脚手架、不动三段汇编字符串"的定点改写，并再次验证生成物不变。

---

## 7. 未修项与建议顺序

本次按"行为不变"的约束没有改动任何逻辑，A 类问题全部保留待确认。建议的修复顺序（按收益/风险比）：

1. **A1、A2**：纯健壮性，不改变任何正常路径的输出，可以立即改。
2. **B1、B2**：只改文档，零风险。
3. **C1、C2**：把重复常量收敛成单一来源，顺手就能消掉 A1 一类隐患。
4. **A3**：需要工具链实测确认后再动（会改变字符串字面量的发射格式，可能影响自举比对）。
5. **A4**：先确定规范口径，再决定改代码还是改文档。
6. **C11**：加静态检查，防止本次的注解与文档再次退化。
