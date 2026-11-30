# Z-Lang

Z-Lang 是面向 RISC-V RV32I 的极简自举编程语言，可选支持 M 扩展硬件乘除法。它自带一套完整的编译器实现，能够在 RISC-V 模拟器中编译自身的源码，并用自举产生的编译器继续编译其他程序。

## 命令行

```
python zlangc.py tests/programs/fib.z -S -o out.s
python zlangc.py tests/programs/m_ext.z -m --run
```

自举编译器同样支持 M 扩展：用阶段一编译 `src/zcc.z` 时，通过 `--set zcc_m_ext=1` 把该开关写进阶段二的全局常量，阶段二生成的代码就会使用硬件乘除法；不设置时阶段二保持纯 RV32I。

```
python zlangc.py src/zcc.z --set zcc_m_ext=1 --build-dir build/zcc_m
```

`-m` 与 `--m-ext` 等价。默认关闭，关闭时乘法、除法与取模调用 `__z_mul`、`__z_div`、`__z_rem` 运行时函数（移位加法与恢复除法实现），生成的映像只需 RV32I。开启后这三类运算直接生成 `mul`、`div`、`rem` 指令，并在汇编与链接阶段使用 `rv32im` 口径。

M 扩展的硬件除法在除数为零时返回 -1，余数返回被除数。Z-Lang 在开启 M 扩展的代码生成中为除法和取模插入了零除检查：除数为零时直接产生 0，与默认运行时库的行为保持一致，因此两种模式对同一程序给出相同输出。

## 核心特征

- 目标架构：默认 RISC-V RV32I，纯基础整数指令集，不依赖 M 扩展
- 可选 M 扩展：开启 `--m-ext` 后直接发射 `mul`、`div`、`rem`，汇编口径切换为 `rv32im`；默认仍使用运行时库的移位加法实现
- 自举闭环兼容两种口径：阶段一固定输出 RV32I 的阶段二；通过 `--set zcc_m_ext=1` 可产出会发射 M 扩展指令的阶段二，两者自编译结果各自稳定
- 语言形态：类 C，支持整数与字节两种标量、全局数组、函数、`if`/`else`、`while`、`break`、`continue`
- 零注释语法：语言层面不存在注释记号，源码中不会出现任何注释
- 栈式寄存器分配：所有局部量位于固定在 `s0` 之上的栈帧槽，表达式临时量压在运算栈
- 完整自举：编译器自身以 Z-Lang 编写，可自编译出逐字节一致的汇编

## 目录结构

```
Z-Lang/
  zlang/                 阶段一编译器，Python 实现
    lexer.py             词法分析
    parser.py            递归下降语法分析
    ast.py               抽象语法树
    semantic.py          语义解析与栈槽分配
    codegen.py           RV32I 代码生成，可选 M 扩展指令
    runtime.py           随程序一起发射的运行时汇编，含 RV32I 与 M 扩展两套
    driver.py            汇编、链接、运行工具链封装
    cli.py               命令行入口
  zlangc.py              阶段一编译器入口脚本
  src/
    zcc.z                阶段二编译器，Z-Lang 实现，可自举
    parts/               阶段二编译器的分片源文件
  tests/
    programs/            Z-Lang 测试程序，含 m_ext.z 与 m_ext_zero.z
    expected/            期望输出
  tools/
    build_source.py      合并分片源文件为 src/zcc.z
    gen_runtime_part.py  从 zlang/runtime.py 生成内嵌运行时片段
    bootstrap_loop.py    自举闭环验证脚本
    check_bootstrap.py   单程序阶段一与自举输出比对
  docs/
    language.md          Z-Lang 语言规范
  test_zlang.py          自动化测试，覆盖词法、语法、代码生成与自举闭环
```

## 快速开始

编译并运行一个程序：

```
python zlangc.py tests/programs/fib.z --build-dir build/fib --run
```

输出：

```
fib(10)=55
```

只生成汇编：

```
python zlangc.py tests/programs/fib.z -S -o build/fib.s
```

查看词法记号或语法树：

```
python zlangc.py tests/programs/fib.z --tokens
python zlangc.py tests/programs/fib.z --ast
```

## 自举闭环

阶段一编译器由 Python 编写，负责把 `src/zcc.z` 编译为 RISC-V 可执行文件。该可执行文件即阶段二编译器，它能够编译自身源码，并可继续编译用户程序。

验证闭环：

```
python tools/bootstrap_loop.py
```

该脚本依次执行：

1. 用阶段一编译器编译 `src/zcc.z`，得到阶段二编译器二进制
2. 用阶段二编译器编译 `src/zcc.z`，输出与阶段一输出逐字符比对
3. 用自举产物重新汇编链接，得到第三代编译器
4. 用第三代编译器编译 `tests/programs/fib.z`，输出与阶段一输出逐字符比对
5. 运行该产物，确认输出为 `fib(10)=55`

## 测试

```
python test_zlang.py
```

覆盖范围：

- 词法：关键字、运算符、字符与字符串转义、位置追踪、注释与位运算的拒绝、未终止构造与整数溢出
- 语法：优先级与结合性、悬垂 `else`、全局与数组声明、链式赋值拒绝、缺失分号
- 语义：未声明名字、同块重复声明、跨块遮蔽、调用实参数量、数组整体赋值、局部槽上限
- 代码生成：运算栈平衡、字节与字数组的访存指令选择、无 M 扩展指令、运行时符号内嵌、标签唯一性
- 程序：六个测试程序在 rv32emu 上的输出比对
- 自举：自编译成功、自编译输出与阶段一输出一致、阶段二编译 fib 输出一致、阶段二产物运行结果正确

## 环境要求

| 组件 | 位置或说明 |
| --- | --- |
| Python | 3.8 及以上 |
| RISC-V 工具链 | `riscv32-unknown-elf-as`、`ld`、`objcopy`，可在 `PATH` 中，或由 `RISCV_TOOLCHAIN_PATH` 指定 |
| RISC-V 模拟器 | `rv32emu.exe`，支持 `--input` 与 `ecall` 风格系统调用 |

代码中不包含任何固定路径，外部程序按以下顺序动态查找：

1. `RISCV_TOOLCHAIN_PATH`：工具链根目录，脚本会自动查找其中的 `bin` 子目录
2. `ZLANG_RISCV_BIN`：兼容旧用法，直接指向工具链 `bin` 目录
3. `PATH`：通过 `shutil.which()` 查找，并按 `riscv64-unknown-elf-`、`riscv-none-elf-`、`riscv32-elf-` 等前缀回退

```
RISCV_TOOLCHAIN_PATH  工具链根目录（推荐）
ZLANG_RISCV_BIN       工具链 bin 目录（兼容旧用法）
ZLANG_EMULATOR        模拟器可执行文件路径（未设置时从 PATH 查找 rv32emu）
```

缺少工具时抛出 `ToolNotFoundError`（`FileNotFoundError` 的子类），提示中会列出已尝试的程序名与目录。

## 编译约定

- 汇编口径：默认 `-march=rv32i -mabi=ilp32 -mno-relax`，开启 M 扩展时为 `-march=rv32im`
- 链接地址：`.text` 起始于 `0x00000000`
- 栈顶：`0x003ffff0`
- 调用约定：实参置于 `a0` 至 `a7`，返回值置于 `a0`，`ra` 与 `s0` 由被调方保存
- 系统调用：`a7=64` 写标准输出，`a7=93` 退出，UART `0x10000000` 读取标准输入

## 许可证

MIT
