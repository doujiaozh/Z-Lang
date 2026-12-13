#!/usr/bin/env python3
"""rv32sim: flat-memory RV32I/M interpreter for Z-Lang images.

The emulator contract is deliberately tiny, because the Z-Lang runtime is tiny:
text is loaded at 0x0, the initial stack pointer comes from _start itself, the
only memory mapped device is a byte-wide UART at 0x10000000, and the only
system calls are write(2) (a7=64) and exit(2) (a7=93).

    rv32sim.py [--max-steps N] [--input FILE] image.bin

This exists so the toolchain can be verified on a machine that has nothing but
Python and the RISC-V binutils.  rv32emu is the reference emulator; this file
agrees with it on every instruction the compiler emits.
"""

import sys

MEM_SIZE = 1 << 22
UART = 0x10000000
MASK = 0xFFFFFFFF
SIGN = 0x80000000


def signed(value):
    return value - 0x100000000 if value & SIGN else value


SEXT12 = tuple(index if index < 0x800 else index - 0x1000 for index in range(0x1000))


class Trap(Exception):
    pass


class Machine:
    def __init__(self, image, stdin_bytes, max_steps, stdout):
        self.mem = bytearray(MEM_SIZE)
        self.mem[0:len(image)] = image
        self.regs = [0] * 32
        self.pc = 0
        self.stdin = stdin_bytes
        self.input_pos = 0
        self.max_steps = max_steps
        self.stdout = stdout
        self.steps = 0
        self.breaks = 0

    def read_byte(self, address):
        if address == UART:
            if self.input_pos >= len(self.stdin):
                return 0
            value = self.stdin[self.input_pos]
            self.input_pos += 1
            return value
        if address >= MEM_SIZE:
            raise Trap("load outside memory at 0x%x" % address)
        return self.mem[address]

    def ecall(self):
        number = self.regs[17]
        if number == 93:
            raise SystemExit(self.regs[10] & 0xFF)
        if number == 64:
            base = self.regs[11]
            count = self.regs[12]
            if base + count > MEM_SIZE:
                raise Trap("write outside memory at 0x%x" % base)
            self.stdout.write(self.mem[base:base + count])
            self.stdout.flush()
            self.regs[10] = count
            return
        raise Trap("unsupported ecall %d" % number)

    def run(self):
        mem = self.mem
        regs = self.regs
        pc = 0
        steps = 0
        limit = self.max_steps
        try:
            while steps < limit:
                steps += 1
                word = mem[pc] | mem[pc + 1] << 8 | mem[pc + 2] << 16 | mem[pc + 3] << 24
                opcode = word & 0x7F
                rd = (word >> 7) & 0x1F
                funct3 = (word >> 12) & 7
                rs1 = (word >> 15) & 0x1F
                rs2 = (word >> 20) & 0x1F
                funct7 = word >> 25
                next_pc = (pc + 4) & MASK

                if opcode == 0x13:
                    immediate = SEXT12[word >> 20]
                    left = regs[rs1]
                    if funct3 == 0:
                        value = left + immediate
                    elif funct3 == 2:
                        value = 1 if signed(left) < immediate else 0
                    elif funct3 == 3:
                        value = 1 if left < (immediate & MASK) else 0
                    elif funct3 == 4:
                        value = left ^ immediate
                    elif funct3 == 6:
                        value = left | immediate
                    elif funct3 == 7:
                        value = left & immediate
                    elif funct3 == 1:
                        value = left << ((word >> 20) & 0x1F)
                    elif funct7 == 0x20:
                        value = signed(left) >> ((word >> 20) & 0x1F)
                    else:
                        value = left >> ((word >> 20) & 0x1F)
                    regs[rd] = value & MASK
                elif opcode == 0x33:
                    left = regs[rs1]
                    right = regs[rs2]
                    if funct7 == 0:
                        if funct3 == 0:
                            value = left + right
                        elif funct3 == 1:
                            value = left << (right & 0x1F)
                        elif funct3 == 2:
                            value = 1 if signed(left) < signed(right) else 0
                        elif funct3 == 3:
                            value = 1 if left < right else 0
                        elif funct3 == 4:
                            value = left ^ right
                        elif funct3 == 5:
                            value = left >> (right & 0x1F)
                        elif funct3 == 6:
                            value = left | right
                        else:
                            value = left & right
                    elif funct7 == 0x20:
                        if funct3 == 0:
                            value = left - right
                        elif funct3 == 5:
                            value = signed(left) >> (right & 0x1F)
                        else:
                            raise Trap("illegal instruction 0x%08x" % word)
                    elif funct7 == 1:
                        value = self.multiply(funct3, signed(left), signed(right), left, right)
                    else:
                        raise Trap("illegal instruction 0x%08x" % word)
                    regs[rd] = value & MASK
                elif opcode == 0x03:
                    address = (regs[rs1] + SEXT12[word >> 20]) & MASK
                    if address == UART:
                        value = self.read_byte(address)
                    elif address >= MEM_SIZE:
                        raise Trap("load outside memory at 0x%x" % address)
                    elif funct3 == 0:
                        value = signed(mem[address])
                    elif funct3 == 4:
                        value = mem[address]
                    elif funct3 == 1:
                        value = signed(mem[address] | mem[(address + 1) & MASK] << 8)
                    elif funct3 == 5:
                        value = mem[address] | mem[(address + 1) & MASK] << 8
                    elif funct3 == 2 or funct3 == 6:
                        value = (mem[address] | mem[(address + 1) & MASK] << 8
                                 | mem[(address + 2) & MASK] << 16
                                 | mem[(address + 3) & MASK] << 24)
                        if funct3 == 2:
                            value = signed(value)
                    else:
                        raise Trap("illegal load funct3 %d" % funct3)
                    regs[rd] = value & MASK
                elif opcode == 0x23:
                    address = (regs[rs1] + SEXT12[(word >> 20) & 0xFE0 | (word >> 7) & 0x1F]) & MASK
                    value = regs[rs2]
                    if address == UART:
                        self.stdout.write(bytes([value & 0xFF]))
                        self.stdout.flush()
                    elif address >= MEM_SIZE:
                        raise Trap("store outside memory at 0x%x" % address)
                    elif funct3 == 0:
                        mem[address] = value & 0xFF
                    elif funct3 == 1:
                        mem[address] = value & 0xFF
                        mem[(address + 1) & MASK] = (value >> 8) & 0xFF
                    elif funct3 == 2:
                        for offset in range(4):
                            mem[(address + offset) & MASK] = (value >> (8 * offset)) & 0xFF
                    else:
                        raise Trap("illegal store funct3 %d" % funct3)
                elif opcode == 0x63:
                    bits = (((word >> 31) << 12) | (((word >> 7) & 1) << 11)
                            | (((word >> 25) & 0x3F) << 5) | (((word >> 8) & 0xF) << 1))
                    immediate = bits - 0x2000 if bits & 0x1000 else bits
                    left = regs[rs1]
                    right = regs[rs2]
                    if funct3 == 0:
                        taken = left == right
                    elif funct3 == 1:
                        taken = left != right
                    elif funct3 == 4:
                        taken = signed(left) < signed(right)
                    elif funct3 == 5:
                        taken = signed(left) >= signed(right)
                    elif funct3 == 6:
                        taken = left < right
                    elif funct3 == 7:
                        taken = left >= right
                    else:
                        raise Trap("illegal branch funct3 %d" % funct3)
                    if taken:
                        next_pc = (pc + immediate) & MASK
                elif opcode == 0x6F:
                    bits = (((word >> 31) << 20) | (((word >> 12) & 0xFF) << 12)
                            | (((word >> 20) & 1) << 11) | (((word >> 21) & 0x3FF) << 1))
                    immediate = bits - 0x200000 if bits & 0x100000 else bits
                    regs[rd] = next_pc
                    next_pc = (pc + immediate) & MASK
                elif opcode == 0x67:
                    target = (regs[rs1] + SEXT12[word >> 20]) & 0xFFFFFFFE
                    regs[rd] = next_pc
                    next_pc = target
                elif opcode == 0x37:
                    regs[rd] = (word & 0xFFFFF000)
                elif opcode == 0x17:
                    regs[rd] = (pc + (word & 0xFFFFF000)) & MASK
                elif opcode == 0x73:
                    if funct3 != 0:
                        raise Trap("illegal system instruction 0x%08x" % word)
                    if (word >> 20) == 0:
                        self.ecall()
                    elif (word >> 20) == 1:
                        self.breaks += 1
                    else:
                        raise Trap("illegal system instruction 0x%08x" % word)
                elif opcode == 0x0F:
                    pass
                else:
                    raise Trap("illegal instruction 0x%08x at 0x%x" % (word, pc))
                regs[0] = 0
                pc = next_pc
            raise Trap("step limit exceeded (%d)" % limit)
        except IndexError:
            raise Trap("program counter outside memory at 0x%x" % pc)
        finally:
            self.steps = steps
            self.pc = pc

    @staticmethod
    def multiply(funct3, s_left, s_right, u_left, u_right):
        if funct3 == 0:
            return s_left * s_right
        if funct3 == 1:
            return (s_left * s_right) >> 32
        if funct3 == 2:
            return (s_left * u_right) >> 32
        if funct3 == 3:
            return (u_left * u_right) >> 32
        if funct3 == 4:
            if s_right == 0:
                return MASK
            if s_left == -0x80000000 and s_right == -1:
                return s_left
            return abs(s_left) // abs(s_right) * (1 if (s_left < 0) == (s_right < 0) else -1)
        if funct3 == 5:
            if u_right == 0:
                return MASK
            return u_left // u_right
        if funct3 == 6:
            if s_right == 0:
                return s_left
            if s_left == -0x80000000 and s_right == -1:
                return 0
            remainder = abs(s_left) % abs(s_right)
            return -remainder if s_left < 0 else remainder
        if u_right == 0:
            return u_left
        return u_left % u_right


def main(argv):
    image_path = None
    input_path = None
    max_steps = 1 << 32
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == "--max-steps":
            index += 1
            max_steps = int(argv[index])
        elif item == "--input":
            index += 1
            input_path = argv[index]
        elif item in ("-h", "--help"):
            sys.stdout.write(__doc__)
            return 0
        else:
            image_path = item
        index += 1
    if image_path is None:
        sys.stderr.write("rv32sim: no image given\n")
        return 2
    with open(image_path, "rb") as handle:
        image = handle.read()
    stdin_bytes = b""
    if input_path:
        with open(input_path, "rb") as handle:
            stdin_bytes = handle.read()
    machine = Machine(image, stdin_bytes, max_steps, sys.stdout.buffer)
    try:
        machine.run()
    except Trap as error:
        sys.stdout.buffer.flush()
        sys.stderr.write("rv32sim: %s\n" % error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
