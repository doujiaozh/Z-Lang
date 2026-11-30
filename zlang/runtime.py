"""RV32I runtime support emitted with every Z-Lang translation unit.

All helpers are written in base RV32I only. Multiplication, division and
remainder are synthesised with shift/add and restoring-division loops so the
generated image never requires the M extension.
"""

HEADER = """\
    .option norelax
    .section .text
    .globl _start
_start:
    li t0, 0x3ffff0
    mv sp, t0
    call main
    call __z_exit
"""

RUNTIME = """\
__z_exit:
    addi sp, sp, -8
    sw ra, 4(sp)
    sw a0, 0(sp)
    call __z_flush
    lw a0, 0(sp)
    li a7, 93
    ecall
    ret
__z_flush:
    la t1, __z_buffer_len
    lw a2, 0(t1)
    beq a2, zero, __z_flush_done
    li a0, 1
    la a1, __z_buffer
    li a7, 64
    ecall
    la t1, __z_buffer_len
    sw zero, 0(t1)
__z_flush_done:
    ret
__z_putc:
    la t0, __z_buffer
    la t1, __z_buffer_len
    lw t2, 0(t1)
    add t0, t0, t2
    sb a0, 0(t0)
    addi t2, t2, 1
    sw t2, 0(t1)
    li t3, 4096
    blt t2, t3, __z_putc_done
    addi sp, sp, -8
    sw ra, 4(sp)
    call __z_flush
    lw ra, 4(sp)
    addi sp, sp, 8
__z_putc_done:
    ret
__z_getc:
    li t0, 0x10000000
    lbu a0, 0(t0)
    ret
__z_print_str:
    addi sp, sp, -16
    sw ra, 12(sp)
    sw s0, 8(sp)
    addi s0, sp, 16
    sw a0, -12(s0)
__z_ps_loop:
    lw t0, -12(s0)
    lbu a0, 0(t0)
    beq a0, zero, __z_ps_done
    addi t0, t0, 1
    sw t0, -12(s0)
    call __z_putc
    j __z_ps_loop
__z_ps_done:
    lw ra, 12(sp)
    lw s0, 8(sp)
    addi sp, sp, 16
    ret
__z_print_int:
    addi sp, sp, -32
    sw ra, 28(sp)
    sw s0, 24(sp)
    addi s0, sp, 32
    sw a0, -12(s0)
    bge a0, zero, __z_pi_mag
    li a0, 45
    call __z_putc
    lw t0, -12(s0)
    sub t0, zero, t0
    sw t0, -12(s0)
__z_pi_mag:
    lw t0, -12(s0)
    bne t0, zero, __z_pi_digits
    li a0, 48
    call __z_putc
    j __z_pi_done
__z_pi_digits:
    sw zero, -16(s0)
__z_pi_loop:
    lw a0, -12(s0)
    li a1, 10
    call __z_rem
    addi a0, a0, 48
    lw t0, -16(s0)
    la t1, __z_digit_stack
    add t1, t1, t0
    sb a0, 0(t1)
    addi t0, t0, 1
    sw t0, -16(s0)
    lw a0, -12(s0)
    li a1, 10
    call __z_div
    sw a0, -12(s0)
    bne a0, zero, __z_pi_loop
__z_pi_emit:
    lw t0, -16(s0)
    beq t0, zero, __z_pi_done
    addi t0, t0, -1
    sw t0, -16(s0)
    la t1, __z_digit_stack
    add t1, t1, t0
    lbu a0, 0(t1)
    call __z_putc
    j __z_pi_emit
__z_pi_done:
    lw ra, 28(sp)
    lw s0, 24(sp)
    addi sp, sp, 32
    ret
__z_mul:
    addi sp, sp, -24
    sw ra, 20(sp)
    sw s0, 16(sp)
    addi s0, sp, 24
    sw a0, -12(s0)
    sw a1, -16(s0)
    sw zero, -20(s0)
    lw a0, -12(s0)
    lw a1, -16(s0)
    bge a0, zero, __z_mul_rhs
    sub a0, zero, a0
    li t0, 1
    sw t0, -20(s0)
__z_mul_rhs:
    bge a1, zero, __z_mul_ready
    sub a1, zero, a1
    lw t0, -20(s0)
    xori t0, t0, 1
    sw t0, -20(s0)
__z_mul_ready:
    li t2, 0
    li t3, 32
__z_mul_loop:
    andi t4, a1, 1
    beq t4, zero, __z_mul_skip
    add t2, t2, a0
__z_mul_skip:
    slli a0, a0, 1
    srli a1, a1, 1
    addi t3, t3, -1
    bne t3, zero, __z_mul_loop
    lw t0, -20(s0)
    beq t0, zero, __z_mul_done
    sub t2, zero, t2
__z_mul_done:
    mv a0, t2
    lw ra, 20(sp)
    lw s0, 16(sp)
    addi sp, sp, 24
    ret
__z_udiv:
    beq a1, zero, __z_udiv_zero
    li t3, 0
    li t4, 32
    li t0, 0
__z_udiv_loop:
    slli t0, t0, 1
    srli t5, a0, 31
    or t0, t0, t5
    slli a0, a0, 1
    slli t3, t3, 1
    bltu t0, a1, __z_udiv_skip
    sub t0, t0, a1
    ori t3, t3, 1
__z_udiv_skip:
    addi t4, t4, -1
    bne t4, zero, __z_udiv_loop
    mv a1, t0
    mv a0, t3
    ret
__z_udiv_zero:
    li a0, 0
    li a1, 0
    ret
__z_div:
    addi sp, sp, -24
    sw ra, 20(sp)
    sw s0, 16(sp)
    addi s0, sp, 24
    sw a0, -12(s0)
    sw a1, -16(s0)
    sw zero, -20(s0)
    lw a0, -12(s0)
    lw a1, -16(s0)
    bge a0, zero, __z_div_rhs
    sub a0, zero, a0
    li t0, 1
    sw t0, -20(s0)
__z_div_rhs:
    bge a1, zero, __z_div_ready
    sub a1, zero, a1
    lw t0, -20(s0)
    xori t0, t0, 1
    sw t0, -20(s0)
__z_div_ready:
    beq a1, zero, __z_div_zero
    call __z_udiv
    lw t0, -20(s0)
    beq t0, zero, __z_div_done
    sub a0, zero, a0
__z_div_done:
    lw ra, 20(sp)
    lw s0, 16(sp)
    addi sp, sp, 24
    ret
__z_div_zero:
    li a0, 0
    lw ra, 20(sp)
    lw s0, 16(sp)
    addi sp, sp, 24
    ret
__z_rem:
    addi sp, sp, -24
    sw ra, 20(sp)
    sw s0, 16(sp)
    addi s0, sp, 24
    sw a0, -12(s0)
    sw a1, -16(s0)
    sw zero, -20(s0)
    lw a0, -12(s0)
    lw a1, -16(s0)
    bge a0, zero, __z_rem_rhs
    sub a0, zero, a0
    li t0, 1
    sw t0, -20(s0)
__z_rem_rhs:
    bge a1, zero, __z_rem_ready
    sub a1, zero, a1
__z_rem_ready:
    beq a1, zero, __z_rem_zero
    call __z_udiv
    mv a0, a1
    lw t0, -20(s0)
    beq t0, zero, __z_rem_done
    sub a0, zero, a0
__z_rem_done:
    lw ra, 20(sp)
    lw s0, 16(sp)
    addi sp, sp, 24
    ret
__z_rem_zero:
    li a0, 0
    lw ra, 20(sp)
    lw s0, 16(sp)
    addi sp, sp, 24
    ret
"""

RUNTIME_M = """\
__z_exit:
    addi sp, sp, -8
    sw ra, 4(sp)
    sw a0, 0(sp)
    call __z_flush
    lw a0, 0(sp)
    li a7, 93
    ecall
    ret
__z_flush:
    la t1, __z_buffer_len
    lw a2, 0(t1)
    beq a2, zero, __z_flush_done
    li a0, 1
    la a1, __z_buffer
    li a7, 64
    ecall
    la t1, __z_buffer_len
    sw zero, 0(t1)
__z_flush_done:
    ret
__z_putc:
    la t0, __z_buffer
    la t1, __z_buffer_len
    lw t2, 0(t1)
    add t0, t0, t2
    sb a0, 0(t0)
    addi t2, t2, 1
    sw t2, 0(t1)
    li t3, 4096
    blt t2, t3, __z_putc_done
    addi sp, sp, -8
    sw ra, 4(sp)
    call __z_flush
    lw ra, 4(sp)
    addi sp, sp, 8
__z_putc_done:
    ret
__z_getc:
    li t0, 0x10000000
    lbu a0, 0(t0)
    ret
__z_print_str:
    addi sp, sp, -16
    sw ra, 12(sp)
    sw s0, 8(sp)
    addi s0, sp, 16
    sw a0, -12(s0)
__z_ps_loop:
    lw t0, -12(s0)
    lbu a0, 0(t0)
    beq a0, zero, __z_ps_done
    addi t0, t0, 1
    sw t0, -12(s0)
    call __z_putc
    j __z_ps_loop
__z_ps_done:
    lw ra, 12(sp)
    lw s0, 8(sp)
    addi sp, sp, 16
    ret
__z_print_int:
    addi sp, sp, -32
    sw ra, 28(sp)
    sw s0, 24(sp)
    addi s0, sp, 32
    sw a0, -12(s0)
    bge a0, zero, __z_pi_mag
    li a0, 45
    call __z_putc
    lw t0, -12(s0)
    sub t0, zero, t0
    sw t0, -12(s0)
__z_pi_mag:
    lw t0, -12(s0)
    bne t0, zero, __z_pi_digits
    li a0, 48
    call __z_putc
    j __z_pi_done
__z_pi_digits:
    sw zero, -16(s0)
__z_pi_loop:
    lw a0, -12(s0)
    li a1, 10
    rem a0, a0, a1
    addi a0, a0, 48
    lw t0, -16(s0)
    la t1, __z_digit_stack
    add t1, t1, t0
    sb a0, 0(t1)
    addi t0, t0, 1
    sw t0, -16(s0)
    lw a0, -12(s0)
    li a1, 10
    div a0, a0, a1
    sw a0, -12(s0)
    bne a0, zero, __z_pi_loop
__z_pi_emit:
    lw t0, -16(s0)
    beq t0, zero, __z_pi_done
    addi t0, t0, -1
    sw t0, -16(s0)
    la t1, __z_digit_stack
    add t1, t1, t0
    lbu a0, 0(t1)
    call __z_putc
    j __z_pi_emit
__z_pi_done:
    lw ra, 28(sp)
    lw s0, 24(sp)
    addi sp, sp, 32
    ret
"""

BSS = """\
    .section .bss
    .align 2
__z_buffer:
    .space 4096
__z_buffer_len:
    .space 4
__z_digit_stack:
    .space 16
"""


def _lines(text):
    return tuple(text.strip("\n").split("\n"))


HEADER_LINES = _lines(HEADER)
RUNTIME_M_LINES = _lines(RUNTIME_M)
RUNTIME_LINES = _lines(RUNTIME)
BSS_LINES = _lines(BSS)


def header_assembly():
    return HEADER_LINES


def runtime_assembly():
    return RUNTIME_LINES


def runtime_assembly_m():
    return RUNTIME_M_LINES


def bss_assembly():
    return BSS_LINES
