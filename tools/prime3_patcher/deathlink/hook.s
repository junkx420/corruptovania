# DeathLink hook for Metroid Prime 3: Corruption, PAL and NTSC-U Rev 0 (T56).
# Assembled by build_hook.py, once per region. The result is checked in as hex in
# apworld/metroidprime3/patcher/deathlink_hook.py. docs/AP_DEATHLINK_T56.md has the mailbox ABI and the gates.
#
# The bl to the environment-damage routine in the player tick (PAL 0x801505DC, NTSC-U 0x8014FAE8) is redirected here.
# At entry r30 = CPlayer, r31 = state manager, r3/r4/f1 = arguments of the original routine (must reach it unchanged).
# Only volatile registers are used. No floating point instruction is used.
#
# Frame (0x60 bytes): +0x00 back chain, +0x04 LR of callees, +0x08 CR, +0x0C r3, +0x10 three player IDs, +0x20 record
#
# Through the gates: r5 = number of the gate being tested, r6 = state manager, r10 = mailbox

hook:
    stwu  r1, -0x60(r1)
    mflr  r0
    stw   r0, 0x64(r1)
    bl    ORIGINAL                  # the call this hook replaced
    mfcr  r0
    stw   r0, 0x08(r1)
    stw   r3, 0x0C(r1)

    lis   r10, MAILBOX@h
    ori   r10, r10, MAILBOX@l
    lis   r6, STATE_MANAGER@h
    ori   r6, r6, STATE_MANAGER@l

# H1: r31 is the state manager and r30 its current player
    li    r5, 1
    cmplw r31, r6
    bne   gates_done
    mr    r3, r30
    bl    require_pointer
    lwz   r3, 0x28(r6)
    bl    require_pointer
    lwz   r0, 0x2184(r3)
    cmplw r0, r30
    bne   gates_done

# H2: CPlayer vtable
    li    r5, 2
    lis   r3, PLAYER_VTABLE@h
    ori   r3, r3, PLAYER_VTABLE@l
    lwz   r0, 0(r30)
    cmplw r0, r3
    bne   gates_done

# H3: the tick was called from the normal actor loop (return address in the frame of the tick's caller)
    li    r5, 3
    lwz   r3, 0(r1)
    bl    require_pointer
    lwz   r3, 0(r3)
    bl    require_pointer
    lwz   r0, 4(r3)
    lis   r3, TICK_RETURN@h
    ori   r3, r3, TICK_RETURN@l
    cmplw r0, r3
    bne   gates_done

# H4: alive bit set, death timer 0, energy a positive finite number (compared as integers)
    li    r5, 4
    lwz   r3, 0x35A0(r30)
    bl    require_pointer
    lbz   r0, 0(r3)
    andi. r0, r0, 0x80
    beq   gates_done
    lwz   r0, 0x3530(r30)
    slwi. r0, r0, 1                 # +0.0 and -0.0
    bne   gates_done
    lwz   r0, 0x0C(r3)
    cmpwi r0, 0
    ble   gates_done
    lis   r4, 0x7F80
    cmpw  r0, r4                    # infinity or NaN
    bge   gates_done
# H11, only for a record without flag 0x4000: not in Hypermode
    lwz   r0, -0x08(r10)            # RECORD + 0x38, the record ends where the mailbox begins
    cmpwi r0, 0
    beq   cinematic
    li    r5, 11
    lwz   r0, 0x94C(r3)
    cmpwi r0, 0
    bne   gates_done

# H5: no cinematic camera
cinematic:
    li    r5, 5
    lwz   r3, 0x38(r6)
    bl    require_pointer
    lwz   r3, 0x34(r3)
    bl    require_pointer
    lwz   r3, 0x30(r3)
    bl    require_pointer
    lwz   r0, 0x38(r3)
    andis. r0, r0, 0x2000
    bne   gates_done

# H6: player has control (clear in the cockpit)
    li    r5, 6
    lbz   r0, 0x34EC(r30)
    andi. r0, r0, 0x20
    beq   gates_done

# H7: normal state, load finished, no transition
    li    r5, 7
    lwz   r0, 0x2B4(r6)
    cmpwi r0, 0
    bne   gates_done
    lwz   r0, 0x2B8(r6)
    cmpwi r0, 6
    bne   gates_done
    lwz   r0, 0x354(r6)
    cmpwi r0, 0
    bne   gates_done

# H8: no cutscene being skipped
    li    r5, 8
    lis   r3, SKIP_POINTER@ha
    lwz   r3, SKIP_POINTER@l(r3)
    bl    require_pointer
    lbz   r0, 0x12C(r3)
    andi. r0, r0, 0x20
    bne   gates_done

# H9: world is not Phaaze
    li    r5, 9
    lis   r3, GAME_STATE_POINTER@ha
    lwz   r3, GAME_STATE_POINTER@l(r3)
    bl    require_pointer
    lwz   r0, 0x08(r3)
    lis   r4, 0x4B07
    ori   r4, r4, 0x619A
    cmplw r0, r4
    bne   gates_passed
    lwz   r0, 0x0C(r3)
    lis   r4, 0xB612
    ori   r4, r4, 0x5B33
    cmplw r0, r4
    beq   gates_done

gates_passed:
    li    r5, 0

# H10: count consecutive gated frames. r9 = frame counter, r11 = count
gates_done:
    stw   r5, 0x18(r10)
    lwz   r9, 0x29C(r6)
    li    r11, 0
    cmpwi r5, 0
    bne   store_count
    lwz   r11, 0x10(r10)
    mftb  r12
    lwz   r3, 0x1C(r10)
    stw   r12, 0x1C(r10)
    subf  r12, r3, r12
    lwz   r3, 0x14(r10)
    stw   r9, 0x14(r10)
    addi  r3, r3, 1
    cmplw r3, r9                    # exactly one frame after the last gated one
    bne   restart_count
    lis   r3, 0x00E8                # 0.25 s at 60.75 MHz, rounded
    cmplw r12, r3                   # the frame counter stands still in pause, the time base does not
    blt   next_count
restart_count:
    li    r11, 0
next_count:
    cmplwi r11, 30
    bge   store_count
    addi  r11, r11, 1
store_count:
    stw   r11, 0x10(r10)

# Request: r7 = ID
    li    r8, 0x20
    dcbf  r10, r8                   # take what is in RAM, not a cached copy
    lwz   r7, 0x20(r10)
    cmplwi r7, 0
    beq   done
    lwz   r0, 0x24(r10)
    lwz   r3, 0(r10)                # magic
    xor   r3, r3, r7
    cmplw r0, r3
    bne   done
    lwz   r0, 0x08(r10)
    cmplw r0, r7
    beq   done
    lwz   r0, 0x28(r10)
    subf  r0, r0, r9
    cmplwi r0, 60
    bgt   expired
    cmplwi r11, 30                  # also covers a failed gate, the count is 0 then
    blt   done

# Fire
    li    r0, 0
    stw   r0, 0x10(r10)
    li    r0, 1
    stw   r0, 0x0C(r10)
    stw   r7, 0x08(r10)
    dcbst 0, r10
    lwz   r0, 8(r30)
    stw   r0, 0x10(r1)
    stw   r0, 0x14(r1)
    stw   r0, 0x18(r1)
    addi  r11, r10, -0x44           # RECORD - 4
    addi  r12, r1, 0x1C
    li    r0, 14
    mtctr r0
copy_record:
    lwzu  r0, 4(r11)
    stwu  r0, 4(r12)
    bdnz  copy_record
    mr    r3, r31
    addi  r4, r1, 0x10
    addi  r5, r1, 0x14
    addi  r6, r1, 0x18
    addi  r7, r1, 0x20
    bl    WRAPPER
    lis   r10, MAILBOX@h
    ori   r10, r10, MAILBOX@l
    li    r5, 3
    lwz   r3, 0x35A0(r30)
    bl    check_pointer
    bne   store_result
    lbz   r0, 0(r3)
    andi. r0, r0, 0x80
    beq   store_result
    li    r5, 2
store_result:
    stw   r5, 0x0C(r10)
    b     done

expired:
    li    r0, 4
    stw   r0, 0x0C(r10)
    stw   r7, 0x08(r10)

done:
    dcbst 0, r10
    lwz   r0, 0x08(r1)
    mtcrf 0xFF, r0
    lwz   r3, 0x0C(r1)
    lwz   r0, 0x64(r1)
    mtlr  r0
    addi  r1, r1, 0x60
    blr

# As check_pointer, but a bad pointer ends the gates (LR is free, it is saved in the frame). Changes r12, too.
require_pointer:
    mflr  r12
    bl    check_pointer
    mtlr  r12
    beqlr
    b     gates_done

# r3 = pointer. Sets cr0.eq if it is word aligned and 0x4000 bytes behind it are still in MEM1 or MEM2.
# Changes r0 and r4. The largest offset used behind a pointer is 0x35A0.
check_pointer:
    andi. r0, r3, 3
    bnelr
    addis r0, r3, -0x8000
    lis   r4, 0x017F
    ori   r4, r4, 0xC000
    cmplw r0, r4
    blt   pointer_ok
    addis r0, r3, 0x7000
    lis   r4, 0x03FF
    ori   r4, r4, 0xC000
    cmplw r0, r4
    blt   pointer_ok
    crclr 2
    blr
pointer_ok:
    cmpw  r0, r0
    blr
