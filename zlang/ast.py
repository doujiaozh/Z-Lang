"""Abstract syntax tree for Z-Lang.

Every node keeps the source position so diagnostics and the bootstrap
implementation can report precise locations. Nodes carry a few slots that the
resolver fills in later (symbol, slot, signature).
"""


class Node:
    __slots__ = ("line", "column")

    def __init__(self, line=0, column=0):
        self.line = line
        self.column = column

    def children(self):
        return ()

    def __repr__(self):
        return type(self).__name__


class Program(Node):
    __slots__ = ("globals", "functions", "strings", "globals_by_name")

    def __init__(self, globals_, functions, strings):
        Node.__init__(self)
        self.globals = globals_
        self.functions = functions
        self.strings = strings
        self.globals_by_name = {}

    def children(self):
        return list(self.globals) + list(self.functions)


class GlobalVar(Node):
    __slots__ = ("name", "is_byte", "element_count", "initializer")

    def __init__(self, name, is_byte, element_count, initializer, line=0, column=0):
        Node.__init__(self, line, column)
        self.name = name
        self.is_byte = is_byte
        self.element_count = element_count
        self.initializer = initializer


class Param(Node):
    __slots__ = ("name", "is_byte")

    def __init__(self, name, is_byte, line=0, column=0):
        Node.__init__(self, line, column)
        self.name = name
        self.is_byte = is_byte


class Function(Node):
    __slots__ = ("name", "return_byte", "params", "body", "locals", "temp_count")

    def __init__(self, name, return_byte, params, body, line=0, column=0):
        Node.__init__(self, line, column)
        self.name = name
        self.return_byte = return_byte
        self.params = params
        self.body = body
        self.locals = []
        self.temp_count = 0

    def children(self):
        return [self.body]


class Block(Node):
    __slots__ = ("statements",)

    def __init__(self, statements, line=0, column=0):
        Node.__init__(self, line, column)
        self.statements = statements

    def children(self):
        return list(self.statements)


class VarDecl(Node):
    __slots__ = ("name", "is_byte", "initializer", "slot")

    def __init__(self, name, is_byte, initializer, line=0, column=0):
        Node.__init__(self, line, column)
        self.name = name
        self.is_byte = is_byte
        self.initializer = initializer
        self.slot = 0


class If(Node):
    __slots__ = ("condition", "then_branch", "else_branch")

    def __init__(self, condition, then_branch, else_branch, line=0, column=0):
        Node.__init__(self, line, column)
        self.condition = condition
        self.then_branch = then_branch
        self.else_branch = else_branch

    def children(self):
        branches = [self.condition, self.then_branch]
        if self.else_branch is not None:
            branches.append(self.else_branch)
        return branches


class While(Node):
    __slots__ = ("condition", "body")

    def __init__(self, condition, body, line=0, column=0):
        Node.__init__(self, line, column)
        self.condition = condition
        self.body = body

    def children(self):
        return [self.condition, self.body]


class Return(Node):
    __slots__ = ("value",)

    def __init__(self, value, line=0, column=0):
        Node.__init__(self, line, column)
        self.value = value

    def children(self):
        if self.value is None:
            return []
        return [self.value]


class Break(Node):
    __slots__ = ()

    def __init__(self, line=0, column=0):
        Node.__init__(self, line, column)


class Continue(Node):
    __slots__ = ()

    def __init__(self, line=0, column=0):
        Node.__init__(self, line, column)


class ExprStmt(Node):
    __slots__ = ("expression",)

    def __init__(self, expression, line=0, column=0):
        Node.__init__(self, line, column)
        self.expression = expression

    def children(self):
        return [self.expression]


class Assign(Node):
    __slots__ = ("target", "value")

    def __init__(self, target, value, line=0, column=0):
        Node.__init__(self, line, column)
        self.target = target
        self.value = value

    def children(self):
        return [self.target, self.value]


class Number(Node):
    __slots__ = ("value",)

    def __init__(self, value, line=0, column=0):
        Node.__init__(self, line, column)
        self.value = value


class StringLiteral(Node):
    __slots__ = ("value", "label")

    def __init__(self, value, label, line=0, column=0):
        Node.__init__(self, line, column)
        self.value = value
        self.label = label


class Identifier(Node):
    __slots__ = ("name", "symbol")

    def __init__(self, name, line=0, column=0):
        Node.__init__(self, line, column)
        self.name = name
        self.symbol = None


class Index(Node):
    __slots__ = ("base", "index")

    def __init__(self, base, index, line=0, column=0):
        Node.__init__(self, line, column)
        self.base = base
        self.index = index

    def children(self):
        return [self.base, self.index]


class Call(Node):
    __slots__ = ("name", "arguments", "signature")

    def __init__(self, name, arguments, line=0, column=0):
        Node.__init__(self, line, column)
        self.name = name
        self.arguments = arguments
        self.signature = None

    def children(self):
        return list(self.arguments)


class Print(Node):
    __slots__ = ("arguments",)

    def __init__(self, arguments, line=0, column=0):
        Node.__init__(self, line, column)
        self.arguments = arguments

    def children(self):
        return list(self.arguments)


class Putc(Node):
    __slots__ = ("value",)

    def __init__(self, value, line=0, column=0):
        Node.__init__(self, line, column)
        self.value = value

    def children(self):
        return [self.value]


class Getc(Node):
    __slots__ = ()

    def __init__(self, line=0, column=0):
        Node.__init__(self, line, column)


class Exit(Node):
    __slots__ = ("value",)

    def __init__(self, value, line=0, column=0):
        Node.__init__(self, line, column)
        self.value = value

    def children(self):
        return [self.value]


class Unary(Node):
    __slots__ = ("operator", "operand")

    def __init__(self, operator, operand, line=0, column=0):
        Node.__init__(self, line, column)
        self.operator = operator
        self.operand = operand

    def children(self):
        return [self.operand]


class Binary(Node):
    __slots__ = ("operator", "left", "right")

    def __init__(self, operator, left, right, line=0, column=0):
        Node.__init__(self, line, column)
        self.operator = operator
        self.left = left
        self.right = right

    def children(self):
        return [self.left, self.right]
