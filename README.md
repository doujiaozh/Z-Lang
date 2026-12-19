# Z-Lang

![Z-Lang banner](docs/assets/banner.svg)

[![CI](https://github.com/doujiaozh/Z-Lang/actions/workflows/ci.yml/badge.svg)](https://github.com/doujiaozh/Z-Lang/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-63%20passed-brightgreen.svg)](test_zlang.py)
[![Bootstrap](https://img.shields.io/badge/bootstrap-SHA256%20fixed%20point-blue.svg)](tools/bootstrap_report.py)



面向 RISC-V RV32I 的自举编程语言。编译器自己就是这门语言写的，并且能把自己编译成
逐字节相同的输出。

没有 GC，没有运行时类型信息，没有 libc，没有第三方后端。两个类型、十二个关键字、
80 KB 的编译器源码，产出一个能编译自己的 84 KB 机器码映像。

## 硬指标

| 项目 | 数值 |
| --- | --- |
| 阶段一编译器（Python，参考实现兼判定基准） | 2,854 行 |
| 阶段二编译器（Z-Lang 自身） | 3,092 行 / 80 KB（其中 22 KB 注释） |
| 编译自身产出的汇编 | 334,810 字节 / 18,698 行 |
| 阶段二映像 | `.text` 84 KB，`.data` 432 B，`.bss` 1.9 MB（全静态，无 `malloc`） |
| 自举固定点 | 两遍编译输出**逐字节相同** |
| 外部依赖 | `as`、`ld`、`objcopy` 三件 GNU binutils |

## 上手

```
python zlangc.py tests/programs/fib.z --run
```

```
fib(10)=55
```

自举闭环：

```
python tools/bootstrap_loop.py
```

跑全部测试：

```
python test_zlang.py
```

需要 Python 3.8+、RISC-V GNU binutils（`riscv32-unknown-elf-*`，`riscv64-unknown-elf-*`
或 `riscv-none-elf-*` 前缀都认）、以及一个模拟器。模拟器优先用 `rv32emu`；
机器上没有的话，仓库自带 `tools/rv32sim.py`（纯 Python，无第三方依赖）：

```
set ZLANG_EMULATOR=tools\rv32sim.py          # cmd
export ZLANG_EMULATOR=tools/rv32sim.py       # sh
```

注意：`tools/rv32sim.py` 是纯 Python 模拟器，跑前端和普通程序没问题，但自举测试步数很大，会非常慢。本地若有原生 C 版 `rv32emu.exe`，建议优先设置 `ZLANG_EMULATOR` 指向它，例如：

```
set ZLANG_EMULATOR=D:\Code\RISC-V-Emu\build\rv32emu.exe
```

## 架构

```
program.z
   │  lexer      字节流 → 记号（6 条平行数组）
   ▼
 tokens ────────── 注释在这里被丢弃，永不进入后续阶段
   │  parser     递归下降 → 语法树（7 条平行数组 + 兄弟链）
   ▼
   ast  ────────── 没有指针：节点下标就是句柄，树就是数组
   │  semantic   名字解析、块作用域、栈槽分配、调用签名
   ▼
   ast' ────────── 语义结果回写到节点空槽，代码生成不再需要符号表
   │  codegen    a0 累加器 + 运算栈 + 定长帧 → RV32I 文本
   ▼
program.s
   │  as / ld / objcopy   （GNU binutils）
   ▼
program.bin ───── 链接地址 0x0，栈顶 0x3FFFF0，直接进模拟器
```

设计上的三个"故意"：

- **没有 `malloc`**。所有容器都是 `.bss` 里的定长数组，容量在编译前定死，越界一律
  报错。自举要的是可复现，不是灵活：同一份源码两次编译，连失败的行号都必须一样。
- **没有指针类型**。`int` 是 32 位有符号数，`byte` 是字节指针；语法树、记号流都是
  平行数组，索引即地址。
- **没有优化器**。不做内联、常量折叠、CSE、寄存器分配。一致性优先于常数因子 ——
  这一点在自举里不是美学问题，而是验收条件。

### 各阶段职责

| 阶段 | 文件 | 输出 | 关键不变量 |
| --- | --- | --- | --- |
| 词法 | `src/parts/02_lexer.z` | 记号数组 `tk/tval/tst/tln/tli/tco` | 注释产出 0 个记号；行号列号在注释内照常推进 |
| 语法 | `03_parser.z` `04_parse_stmt.z` | 节点数组 `nk/na..nf` | 单记号前瞻，无回溯；`a = b = c` 天然非法 |
| 语义 | `05_sem.z` | 回写 `nb/nc/nd` 槽 | 作用域 = 符号栈 + 水位；出块回退，相邻块复用槽号 |
| 代码生成 | `06_gen_expr.z` `06_gen_stmt.z` | RV32I 汇编文本 | push/pop 严格配平；帧 1024 字节，`-4*(k+1)(s0)` |
| 运行时 | `src/parts/07_runtime.z`（生成物） | `_start` 与 `__z_*` | 只用 RV32I，不依赖 libc 与 crt0 |

## RV32I 后端

寄存器约定，全部由代码生成阶段维持，后端不留任何状态：

```
a0       当前表达式的值
t0       二元运算的左操作数（右值算完后从运算栈弹出）
sp       运算栈顶，push/pop 各一条指令
s0       帧基址，第 k 个槽恒在 -4*(k+1)(s0)
```

帧布局（每个函数一律 1024 字节，没有例外）：

```
       高地址
       +------------------+  ← 调用者的 sp
       | 返回地址 ra      |  +4
       | 调用者的 s0      |  +0   ← mv s0, sp
       +------------------+  ← s0
       | 槽 0 = 参数 0    |  -4
       | 槽 1 = 参数 1    |  -8
       | ...              |        （参数占 0..n-1 号槽）
       | 槽 k = 局部量    |  -4*(k+1)
       +------------------+  ← s0 - 1024 = 新的 sp
       | 表达式临时量     |        返回时由 mv sp, s0 一次性回收
       低地址
```

定长帧浪费空间（多数函数用不到 200 个字），换来的是任何 `return` 都能用同一条
`mv sp, s0` 收尾 —— 不需要记录"此刻压了几个临时量"。

比较运算不产生分支，全用 `slt`/`sltiu` 组合；`&&` 与 `||` 必须短路，所以走标签。
乘除在纯 RV32I 上是运行时库（移位加法、恢复除法，各 32 轮），M 扩展下直接发射
`mul`/`div`/`rem`。

除法有个坑值得单独说：RV32M 规定除零结果**由实现定义**。编译器不赌硬件行为，
在 `div`/`rem` 之前判零，为零直接给 0 —— 与运行时库路径逐位一致。于是同一个程序
在 `--m-ext` 开关两侧输出完全相同，`INT_MIN / -1`、`INT_MIN % 10` 也一样。

## 自举流程

```
stage 1（Python）──编译──> src/zcc.z ──> a.s ──as/ld/objcopy──> Z1
                                                          │
                        Z1 ──编译──> src/zcc.z ──> b.s   │
                                                          ▼
                                       断言 b.s == a.s（固定点）
```

`tools/bootstrap_loop.py` 依次做：

1. 用阶段一编译 `src/zcc.z`，得到汇编 `a.s` 与编译器二进制 `Z1`；
2. 用 `Z1` 编译 `src/zcc.z`，输出 `b.s`，与 `a.s` **逐字节比对**；
3. 用 `b.s` 重新汇编链接，得到第三代编译器 `Z2`；
4. 用 `Z2` 编译 `tests/programs/fib.z`，输出与阶段一输出逐字节比较；
5. 运行该产物，确认输出 `fib(10)=55`。

M 扩展口径同样闭合：`--set zcc_m_ext=1` 把开关写进阶段二的全局常量，产出的编译器
会发射 `mul`/`div`/`rem`；它自编译 `src/zcc.z` 的输出，与阶段一 `-m` 的输出逐字节
相同（`BootstrapMExtensionTest`）。

**为什么阶段一不删掉？** 因为它不是脚手架，是判定基准。两份独立实现喂同一个输入，
输出必须一致：任何一边被改坏，固定点立刻断裂。这就是这个仓库里唯一有效的
"编译正确性证明"。

另外，仓库里**没有 C 实现**。阶段一是 Python，阶段二是 Z-Lang 自己，没有第三个版本，
也没有把自举产物直接塞进 `git`。

## 为什么只借 GNU binutils，不碰 LLVM

编译器生成的是**文本汇编**。把文本汇编变成目标文件、再变成固定地址的可执行映像，
是汇编器和链接器的工作，和"语言能不能自举"没有关系。所以这条边界划在 `.s` 之后：

```
本仓库负责：     程序 → RV32I 汇编文本
GNU binutils：   汇编文本 → .o → 固定地址映像 → 裸二进制
```

- **不用 LLVM。** 目标指令集只有 40 条，ISel 不是难点；引 LLVM 等于把 80 KB 的
  编译器换成一个链接 libLLVM 的几百 MB 程序，外带一门要长期维护的 IR。这里的问题
  是"自己吃自己"，不是"如何生成高质量机器码"。
- **不生成 C 再交给 GCC。** 那条路的自举是假的：编译器真正的价值在"语法树 → 指令"
  这一段，转译成 C 相当于把这段交给别人。
- **不自研汇编器与链接器。** 那会把问题偷换成"什么时候写完一个 ELF 链接器+重定位器"，
  并且和语言设计毫无关系。
- **但边界要看清楚**：从字节到指令的每一步都是这个仓库自己的 —— 词法、语法、语义、
  栈槽分配、ABI、运行时、系统调用序列。`as` 只看到已经定型的汇编文本。

一句话：GNU 是工具，不是后端。

## 关于注释

早期版本刻意没有注释语法。原因很直接：自举的验收条件是"两遍编译逐字节一致"，
任何新语法都会给这个等式增加一个变量；当时需要把注意力全部留给固定点。

现在加了 —— 方式决定了它不会破坏上面那条等式：

- `//` 行注释与 `/* */` 块注释（不嵌套），**在词法层被丢弃**，产出 0 个记号、
  0 个语法节点、0 行机器码；
- 字符串与字符常量里的 `//`、`/*` 不是注释；
- 注释内的换行照常推进行号，报错位置不受影响。

于是发生了一件可以直接验证的事：**阶段二编译器现在带着 22 KB 的注释（占源码 28%），
而它的自编译输出仍然与阶段一逐字节相同**。注释加得进去、机器码一个字节不变，
这本身就是"注释只是词法噪声"的证明，也是固定点还在的证明。

注释写什么：不变量、内存布局、边界值、为什么这么做。不写"本函数用于……"。
例：

```
/* 递归深度闸门。解析、语义、代码生成三条路径都是递归下降，而每个函数的栈帧
 * 固定 1024 字节：不设闸门，一个 2000 层的表达式就能把栈推过 0x3ffff0 之前的
 * 边界，静默踩坏 .bss。128 层只吃掉 2.1 MB 栈空间的 6%，离边界还很远。
 * 阶段一用同一个上限，两遍编译对"过深输入"给出同一个判决。 */
```

## 项目结构

```
Z-Lang/
  zlang/                 阶段一编译器（Python，语义等价参考实现）
    lexer.py             词法：注释在此丢弃
    parser.py            递归下降语法分析 + 深度闸门
    ast.py               语法树节点
    semantic.py          名字解析、槽分配、下标基址检查
    codegen.py           RV32I 代码生成，可选 M 扩展
    runtime.py           随程序发射的运行时汇编（RV32I 与 M 两套）
    driver.py            工具链发现、汇编、链接、模拟器调用
    cli.py               命令行
  zlangc.py              阶段一入口
  src/
    zcc.z                阶段二编译器（生成物，由 parts 拼接）
    parts/               阶段二源码分片，可读版本
  tools/
    build_source.py      拼接 parts → src/zcc.z
    gen_runtime_part.py  从 zlang/runtime.py 生成 07_runtime.z
    bootstrap_loop.py    自举闭环验证
    check_bootstrap.py   单程序两阶段输出比对
    rv32sim.py           零依赖 RV32I+M 模拟器（4 MB 平铺地址空间）
  tests/
    programs/            语言测试程序
    expected/            期望输出
    test_frontend.py     前端单元测试
    test_driver.py       工具链发现测试
  docs/language.md       语言规范（含全部硬上限）
  test_zlang.py          主测试套件
```

## 测试

```
python test_zlang.py
```

覆盖：

- **词法**：关键字、转义、位置追踪、注释（含未闭合块注释、字符串内的斜线）、
  位运算拒绝、字面量溢出、未终止构造；
- **语法**：优先级与结合性、悬垂 `else`、链式赋值拒绝、嵌套深度拒绝；
- **语义**：未声明名字、同块重名、跨块遮蔽、实参个数、数组整体赋值、
  `int` 标量取下标拒绝、局部槽上限、`--set` 名字校验；
- **代码生成**：运算栈配平、字节/字访存选择、无 M 扩展指令、运行时内嵌、标签唯一；
- **程序**：七个测试程序在模拟器上的输出比对（含 `INT_MIN` 的打印/除法/取模/乘法）；
- **自举**：自编译成功、与阶段一输出逐字节一致、阶段二编译 `fib.z` 一致、产物输出正确；
- **M 扩展**：两种口径输出相同、除零保护、阶段二在两种口径下与阶段一逐字节一致，
  以及 M 口径的自编译固定点。

## 已知边界

诚实清单，都是设计选择而不是待办事项：

- 单编译单元，没有头文件与 `include`；
- 没有 `malloc`、没有字符串库、没有浮点；
- 没有栈保护：栈从 `0x3FFFF0` 往下长，越界是静默毁坏（需要 4 MiB RAM）；
- 定长帧，每个函数 1 KB，局部槽上限 200；
- 除法是 O(32) 的软件循环（或用 M 扩展一条指令）；
- 块注释不嵌套；标识符只认 ASCII；
- 递归深度硬上限 128 层，标签 2000 个，源码 128 KiB —— 全部列在
  [`docs/language.md`](docs/language.md) 第 9 节。

## 许可

MIT

## 自举固定点与 SHA-256 报告

运行：

    python tools/bootstrap_report.py

脚本会执行 stage1 -> 自编译 stage2 -> stage2 编译 `fib.z` 的完整固定点验证，并输出每个阶段汇编/二进制的 SHA-256、字节大小以及比较结果。报告同时写入 `build/bootstrap_report/report.json`。

CI 会在主测试之后运行该脚本，用于记录固定点哈希；任一阶段不一致时返回非零退出码。


**视频演示**：[B站：从零写一个能自己编译自己的编译器](https://www.bilibili.com/video/BV1zGUzz7EVz)

## Fixed-point bootstrap proof

Stage 1 and Stage 2 produce identical assembly and binary SHA-256:

| Artifact | SHA-256 | Bytes |
| --- | --- | --- |
| Assembly (both stages) | `f4357bd6a3a5b63a7f21951dfb6fdd2d7feef8d9fa4da4d485cc771841ef5913` | 334810 |
| Binary (both stages) | `1ed365588f83d73d729d9b762a509e1de8d179dc7292cd5379fe3fc184028f8d` | 84316 |

![Z-Lang bootstrap proof](docs/assets/zlang-bootstrap-proof.png)

Reproduce:

```bash
python tools/bootstrap_report.py
```

## Z Universe

- [Z-OS](https://github.com/doujiaozh/Z-OS) — from-scratch x86_64 64-bit OS
- [Z-Lang](https://github.com/doujiaozh/Z-Lang) — self-hosting compiler
- [GhostGPU](https://github.com/doujiaozh/GhostGPU) — pure Verilog RTL GPU
- [RISC-V-Emu](https://github.com/doujiaozh/RISC-V-Emu) — RV32 interpreter + JIT emulator
- [gpu-portability-kit](https://github.com/doujiaozh/gpu-portability-kit) — GPU portability scanner with SARIF
- [win-disk-reclaim](https://github.com/doujiaozh/win-disk-reclaim) — whitelist disk scanner
