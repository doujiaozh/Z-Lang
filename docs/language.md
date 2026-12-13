# Z-Lang 语言规范

面向 RISC-V RV32I 的极简自举语言。两种类型、十二个关键字、两段式自举编译器。
语法形态是 C 的真子集：去掉指针算术、结构体、`for`、位运算和运算符重载，只留下
能被一个 8 万字节的编译器完整吃下的部分。

## 1. 设计原则

1. **单文件编译单元**。一个 `.z` 文件就是一个程序，没有头文件、没有 `include`、
   没有链接期符号可见性问题。
2. **注释是词法噪声**。`//` 与 `/* */` 在扫描阶段就被丢弃，不产生记号，
   因此注释怎么写都不会影响生成的机器码（见第 2 节）。
3. **可被自身完全实现**。所有语法构造都可以用有限前瞻的递归下降分析；
   编译器的每一个数据结构都能用 `int` 与 `byte` 数组表达。
4. **默认纯 RV32I**。乘法、除法、取模由随程序发射的运行时以移位加与恢复除法实现；
   打开 M 扩展后直接发射 `mul`/`div`/`rem`，两种口径的输出语义完全一致。
5. **栈式分配，不做图着色**。局部量在固定栈帧内的固定槽位，表达式临时量压运算栈。

## 2. 词法

- 空白：空格、制表符、回车、换行，仅用于分隔记号。
- 注释：
  - 行注释 `//`，直到行尾；
  - 块注释 `/* ... */`，直到第一个 `*/`，**不嵌套**；
  - 两种注释都只存在于词法层：它们产出 0 个记号，也不进入语法树；
  - 注释内的换行照常推进行号，所以注释之后的报错位置依然准确；
  - 字符串与字符常量内部的 `//`、`/*` 不是注释。
- 标识符：`[A-Za-z_][A-Za-z0-9_]*`。只认 ASCII。
- 整数常量：十进制数字序列，取值 0 到 2147483647；超出即词法错误。
- 字符常量：`'a'`，支持 `\n \t \r \0 \\ \' \" \a \b \f \v`，值为 0 到 255。
- 字符串常量：`"..."`，不允许跨行；转义序列**原样保留**在记号里，
  由汇编器的 `.asciz` 解释一次，所以从源码到 `.rodata` 只有一次转义解码。
- 关键字：`int byte if else while return break continue print putc getc exit`。
- 运算符与分隔符：`( ) { } [ ] ; , = + - * / % ! < <= > >= == != && ||`。
- `&` 与 `|` 不是合法记号：本语言没有位运算，写出单目形式会被明确拒绝。

## 3. 类型

| 类型 | 含义 | 元素宽度 | 访存 |
| --- | --- | --- | --- |
| `int` | 32 位有符号整数；可声明为数组 | 4 字节 | `lw` / `sw`，下标乘 4 |
| `byte` | 32 位容器，语义是**字节地址**（字节指针）；可声明为数组 | 1 字节 | `lbu` / `sb`，下标乘 1 |

规则：

1. 标量只有 `int` 与 `byte` 两种，在栈帧里都占一个字。
2. 数组只能声明在全局作用域：`int a[8];`、`byte b[64];`。
3. 数组名在表达式中求值为首地址（不是第一个元素）。
4. 下标 `base[index]`：基址必须是字符串字面量、全局数组或 `byte` 标量/参数。
   `int` 标量没有地址可言，对它取下标是语义错误 —— 这一点在两段编译器里都会拒绝。
5. 算术运算不做指针缩放：`p + 1` 对 `byte` 指针前进 1 字节，对 `int` 数组基址也是 1 字节。
6. 下标表达式的结果类型是 `int`（字节读取结果落在 0 到 255）。

## 4. 声明

```
int g;
int g = 7;
int table[16];
byte buffer[256];
byte cursor;

int add(int a, int b) { return a + b; }
```

- 全局标量的初值必须是整数字面量、字符字面量或它们的负值。
- 全局数组零初始化，位于 `.bss`；全局标量位于 `.data`。
- 函数最多 8 个参数，参数类型为 `int` 或 `byte`；返回类型为 `int` 或 `byte`。
  没有返回值时写 `int` 并 `return 0;`。
- 函数允许前向引用：语义分析先收集全部名字，再解析函数体。
- 名字必须声明后使用；同名重定义是错误（全局变量、函数、同一块内的局部量）。
- 局部变量可以遮蔽外层同名的局部量，出块即失效。

## 5. 语句

```
statement := ';'
           | block
           | type IDENT ';'
           | type IDENT '=' expression ';'
           | 'if' '(' expression ')' statement ('else' statement)?
           | 'while' '(' expression ')' statement
           | 'return' expression? ';'
           | 'break' ';'
           | 'continue' ';'
           | expression ';'
           | expression '=' expression ';'
block     := '{' statement* '}'
```

- 赋值只是语句，不是表达式，因此 `a = b = c;` 不合法。
- 赋值左值只能是变量或下标表达式。
- `break` 与 `continue` 只允许出现在 `while` 体内（代码生成阶段检查）。
- 语句体可以是单条语句，也可以是大括号块；`else` 绑定最近的未配对 `if`。

## 6. 表达式

优先级由低到高：

| 级别 | 运算符 | 结合性 |
| --- | --- | --- |
| 1 | `\|\|` | 左 |
| 2 | `&&` | 左 |
| 3 | `==` `!=` | 左 |
| 4 | `<` `<=` `>` `>=` | 左 |
| 5 | `+` `-` | 左 |
| 6 | `*` `/` `%` | 左 |
| 7 | `-` `!`（前缀） | 右 |
| 8 | `f(...)`、`a[...]`、`(...)` | 左 |

- 比较与逻辑运算的结果为 0 或 1；`&&` 与 `||` 短路求值。
- 除法与取模向零截断（与 C 相同）：`-7 / 2 == -3`，`-7 % 2 == -1`。
- 除数为零时结果定义为 0，两种口径（运行时库 / M 扩展）一致。
- `-2147483648` 不能写字面量（正字面量上限是 2147483647），写 `0 - 2147483647 - 1`；
  打印、除法、取模、乘法对 `INT_MIN` 都按补码语义处理。

## 7. 内建函数

| 形式 | 语义 |
| --- | --- |
| `print(e1, e2, ...)` | 逐个实参输出。字符串字面量与 `byte` 名字按 NUL 结尾字符串输出；其余表达式按有符号十进制输出。不追加换行。 |
| `putc(e)` | 输出一个字节（低 8 位）。 |
| `getc()` | 从 UART `0x10000000` 读一个字节，返回 0 表示输入结束。 |
| `exit(e)` | 冲刷输出缓冲并以 `e & 255` 为退出码终止。 |

输出经 4096 字节缓冲后批量写往标准输出，程序退出时冲刷。这三个名字不能被重新定义。

## 8. 代码生成约定

- 目标：RV32I，`-march=rv32i -mabi=ilp32 -mno-relax`；链接地址 `0x0`；栈顶 `0x3FFFF0`。
- 调用约定：实参依次放入 `a0`–`a7`，返回值在 `a0`；`ra` 与 `s0` 由被调方保存；
  `t0`–`t6`、`a0`–`a7` 由调用方认为随时会被踩掉。
- 栈帧：定长 1024 字节。`s0` 为帧基址，第 `k` 个槽位于 `-4*(k+1)(s0)`；
  参数占用 0 到 n-1 号槽；表达式临时量压在帧之下，返回时由 `mv sp, s0` 一次性回收。
- 局部槽上限 200 个（含参数），超限是编译错误。
- 生成的 `.s` 自带全部运行时代码（`_start` 与 `__z_*` 符号），可直接交给
  `riscv32-unknown-elf-as` 汇编，不依赖 libc、不依赖 crt0。

## 9. 硬边界

两段编译器使用同一组上限；任何一条被突破都是编译错误，而不是未定义行为。

| 项 | 上限 | 说明 |
| --- | --- | --- |
| 源文件 | 128 KiB | 阶段二的源码区是 `byte src[131072]` |
| 记号 | 42000 | 编译 `zcc.z` 自身用掉 12,417 |
| 语法节点 | 26000 | 一个节点 7 个字；`zcc.z` 自身约 7,000 |
| 全局变量 | 220 | |
| 函数 | 160 | |
| 字符串字面量 | 400 | |
| 函数内符号 | 400 | 参数 + 局部量 |
| 局部槽 | 200 | 一帧 1024 字节 |
| 参数 | 8 | 受 `a0`–`a7` 限制 |
| 语句嵌套 | 128 层 | 递归下降的栈帧是 1 KB |
| 表达式嵌套 | 128 层 | 同上；左结合长链也算深度 |
| 语句块嵌套 | 40 层 | 块作用域栈 `sbl[]` 的尺寸 |
| 循环嵌套 | 40 层 | `break`/`continue` 栈的尺寸 |
| 汇编标签 | 2000 | 每个 `if`/`while`/`&&`/`\|\|`/除法各占若干个 |

语句与表达式的深度由同一把闸门计数（解析、语义、代码生成三条递归路径共用），
所以"块套块套 if 套 while"这类混合嵌套按总和计算。

## 10. 文法摘要

```
program        := top_level* EOF
top_level      := type IDENT '(' param_list? ')' block
                | type IDENT ('[' NUMBER ']' | ('=' constant)?) ';'
param_list     := param (',' param)*
param          := type IDENT
type           := 'int' | 'byte'
constant       := '-'? (NUMBER | CHAR)
statement      := ';' | block | type IDENT ('=' expression)? ';'
                | 'if' '(' expression ')' statement ('else' statement)?
                | 'while' '(' expression ')' statement
                | 'return' expression? ';'
                | 'break' ';' | 'continue' ';'
                | expression ('=' expression)? ';'
expression     := or_expr
or_expr        := and_expr ('||' and_expr)*
and_expr       := equality ('&&' equality)*
equality       := relational (('==' | '!=') relational)*
relational     := additive (('<' | '<=' | '>' | '>=') additive)*
additive       := multiplicative (('+' | '-') multiplicative)*
multiplicative := unary (('*' | '/' | '%') unary)*
unary          := ('-' | '!') unary | postfix
postfix        := primary ('[' expression ']')*
primary        := NUMBER | CHAR | STRING | IDENT | IDENT '(' arguments? ')'
                | '(' expression ')'
                | 'print' '(' arguments? ')' | 'putc' '(' expression ')'
                | 'getc' '(' ')' | 'exit' '(' expression ')'
arguments      := expression (',' expression)*
```

## 11. M 扩展

语言本身不区分目标是否带 M 扩展，差异只在代码生成：

- 默认：`*`、`/`、`%` 调用 `__z_mul`、`__z_div`、`__z_rem`（移位加 / 恢复除法），
  生成的映像只需要 RV32I。
- `--m-ext`：直接发射 `mul`、`div`、`rem`，汇编口径切换为 `rv32im`。
- 零除：RV32M 规定除零结果由实现定义，编译器不依赖它；发射 `div`/`rem` 之前先判零，
  为零则直接给 0，与运行时库的行为一致。
- 阶段二编译器用全局常量 `zcc_m_ext` 表示同一开关，默认 0；
  阶段一通过 `--set zcc_m_ext=1` 覆盖它的初值，即可产出会发射 M 扩展指令的阶段二编译器。

## 12. 命令行

```
python zlangc.py program.z -S -o program.s      # 只生成汇编
python zlangc.py program.z --build-dir build/x  # 汇编、链接、objcopy
python zlangc.py program.z --run                # 再送进模拟器跑
python zlangc.py program.z -m --run             # 目标带 M 扩展
python zlangc.py program.z --tokens / --ast     # 看记号流 / 看语法树
python zlangc.py src/zcc.z --set zcc_m_ext=1    # 覆盖全局标量的初值
```

`--set NAME=VALUE` 只作用于已声明的全局标量；名字不存在或指向数组都会报错。
