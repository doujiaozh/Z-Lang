# Z-Lang 语言规范

Z-Lang 是面向 RISC-V RV32I 的极简自举语言。它只有两种类型、十一种关键字、无注释语法，语法形态接近极简 C。

## 1. 设计原则

1. 零注释语法：语言没有单行注释、块注释与文档注释。代码即规范，源码中不存在任何注释记号。
2. 单文件编译单元：一个 `.z` 文件即为一个完整程序，不设头文件与 include。
3. 短语法定长：所有语法构造都可以用有限前瞻做递归下降分析，便于自举实现。
4. 目标指令集为纯 RV32I：乘法、除法、取模由运行时库以移位加/移位减实现，生成代码不依赖 M 扩展。
5. 所有局部量分配在栈帧内，表达式求值使用运算栈，不使用图着色寄存器分配。

## 2. 词法

- 空白：空格、制表符、回车、换行，仅用于分隔记号。
- 标识符：`[A-Za-z_][A-Za-z0-9_]*`。
- 整数常量：十进制数字序列，取值范围 0 到 2147483647。
- 字符常量：`'a'`，支持转义 `\n \t \r \0 \\ \' \" \a \b \f \v`，值为 0 到 255。
- 字符串常量：`"..."`，内容中不允许出现换行；转义序列原样保留在字符串字面量中，由汇编器 `asciz` 解释。
- 关键字：`int byte if else while return break continue print putc getc`。
- 运算符与分隔符：`( ) { } [ ] ; , = + - * / % ! < <= > >= == != && ||`。
- 注释：不存在。

## 3. 类型

| 类型 | 含义 | 元素宽度 | 索引方式 |
| --- | --- | --- | --- |
| `int` | 32 位有符号整数；也可声明为数组 | 4 字节 | `lw` / `sw`，下标乘以 4 |
| `byte` | 32 位容器，语义为字节地址（字节指针）；也可声明为字节数组 | 1 字节 | `lbu` / `sb`，下标乘以 1 |

规则：

1. 标量只有 `int` 与 `byte` 两种，均占 4 字节栈槽。
2. 数组只能声明在全局作用域，`int a[8];` 与 `byte b[64];`。
3. 数组名在表达式中求值为首地址。
4. 下标表达式 `base[index]`：当 `base` 的静态类型为 `byte` 时按字节读写；当 `base` 为 `int` 数组时按字读写（地址加 `index*4`）。
5. 算术运算不做指针缩放：`p + 1` 对 `byte` 指针前进 1 字节，对 `int` 数组基址前进 1 字节（需要字步进时用下标）。
6. 下标表达式的结果类型为 `int`（字节读取结果落在 0 到 255）。

## 4. 声明

```
int g;
int g = 7;
int table[16];
byte buffer[256];
byte cursor;

int add(int a, int b) { return a + b; }
```

- 全局标量可带常量初值，初值必须是整数字面量、字符字面量或它们的负值。
- 全局数组零初始化，位于 `.bss`。
- 函数最多 8 个参数，参数类型为 `int` 或 `byte`；返回类型为 `int` 或 `byte`，无返回值时写 `int` 并 `return 0;`。
- 函数与全局变量遵循先声明后使用；函数调用允许前向引用（汇编器统一解析）。
- 函数体中的局部变量必须显式声明，`int x;` 或 `int x = expr;`，不得遮蔽全局数组名。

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

- 赋值仅以语句形式出现，不是表达式，因此 `a = b = c;` 不合法。
- 赋值左值只允许变量或下标表达式。
- `break` 与 `continue` 只允许出现在 `while` 体内。
- 语句体可以是单条语句，也可以是大括号块。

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

- 比较与逻辑运算的结果为 0 或 1。
- `&&` 与 `||` 短路求值。
- 除法与取模向零截断，除数为零时行为由运行时库定义为返回 0。

## 7. 内建函数

| 形式 | 语义 |
| --- | --- |
| `print(e1, e2, ...)` | 逐个实参输出。字符串字面量与 `byte` 型变量按 NUL 结尾字符串输出；其余表达式按有符号十进制输出。不追加换行。 |
| `putc(e)` | 输出一个字节（低 8 位）。 |
| `getc()` | 从标准输入读取一个字节，返回 0 表示输入结束。 |
| `exit(e)` | 冲刷输出缓冲并以 `e & 255` 作为退出码终止程序。 |

输出经 4096 字节缓冲后批量写往标准输出，程序退出时冲刷。

## 8. 代码生成约定

- 目标：RV32I，`-march=rv32i -mabi=ilp32`，链接地址 0x0，栈顶 0x3FFFF0。
- 调用约定：实参依次放入 `a0` 到 `a7`，返回值位于 `a0`；`ra` 与 `s0` 由被调方保存。
- 栈帧：固定 256 字节局部区，`s0` 为帧基址，第 `k` 个局部槽位于 `-4*(k+1)(s0)`；表达式临时量压在被调方栈帧之下。
- 局部槽上限 64 个，超出时报编译错误。
- 生成的汇编文件自带全部运行时代码（`__z_*` 符号），可直接被 `riscv32-unknown-elf-as` 汇编。

## 9. 文法摘要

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
                | IDENT '(' arguments? ')'
primary        := NUMBER | CHAR | STRING | IDENT | '(' expression ')'
                | 'print' '(' arguments? ')' | 'putc' '(' expression ')'
                | 'getc' '(' ')'
arguments      := expression (',' expression)*
```

## M 扩展

语言本身不区分目标是否带 M 扩展，差异只体现在代码生成。默认的乘法、除法与取模分别调用 `__z_mul`、`__z_div`、`__z_rem`，运行时以移位加法和恢复除法实现，只用 RV32I。开启 `--m-ext` 后直接生成 `mul`、`div`、`rem`，并改用只含 M 指令的运行时路径。

除零语义在两种模式下一致：结果为 0。默认运行时在零除分支返回 0；M 扩展路径在生成 `div`、`rem` 之前插入非零判断，除数为零时跳转到返回 0 的分支，因此不依赖硬件在零除时返回 -1 的行为。

阶段二编译器用全局常量 `zcc_m_ext` 表示同一开关，默认值为 0。阶段一通过 `--set zcc_m_ext=1` 覆盖该常量的初始值，即可产出会发射 M 扩展指令的阶段二编译器。
