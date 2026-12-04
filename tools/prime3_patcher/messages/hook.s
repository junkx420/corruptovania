# In-game message hook for Metroid Prime 3: Corruption, PAL and NTSC-U Rev 0 (T63, SPEC E39).
# Assembled by build_hook.py, once per region. The result is checked in as hex in
# apworld/metroidprime3/patcher/message_hook.py. docs/AP_INGAME_MESSAGES_T63.md has the mailbox ABI and the gates.
#
# The bl that follows the DeathLink call site in the player tick (PAL 0x801505EC, NTSC-U 0x8014FAF8) is redirected
# here. At entry r30 = CPlayer, r31 = state manager, r3/r4/f1 = arguments of the original routine (must reach it
# unchanged). After the call the tick reloads f1, r3 and r4 and reads no CR (T63 static check), so the hook uses only
# volatile registers and CR0. No floating point instruction is used.
#
# The text buffer follows the mailbox (MAILBOX + 0x40, 0x100 bytes). The HUD keeps a shallow reference to it until
# its memo timer reaches 0, so the client writes the buffer only while gate G3 is open.
#
# Frame (0x110 bytes): +0x00 back chain, +0x04 LR of callees, +0x08 wstring {data, rep, length}, +0x18 SHudMemoInfo
# (0xE8 bytes, only the fields a type 0 memo reads are set)
#
# r6 = state manager, r7 = request ID, r9 = frame counter, r10 = mailbox, r5 = gate being tested

hook:
    stwu  r1, -0x110(r1)
    mflr  r0
    stw   r0, 0x114(r1)
    bl    ORIGINAL                  # the call this hook replaced

    lis   r6, STATE_MANAGER@h
    ori   r6, r6, STATE_MANAGER@l
    cmplw r31, r6
    bne   leave

# Request: valid, new, within its lease
    lis   r10, MAILBOX@h
    ori   r10, r10, MAILBOX@l
    li    r8, 0x20
    dcbf  r10, r8                   # take what is in RAM, not a cached copy
    lwz   r7, 0x20(r10)
    cmplwi r7, 0
    beq   leave
    lwz   r0, 0x24(r10)
    lwz   r3, 0(r10)                # magic
    xor   r3, r3, r7
    cmplw r0, r3
    bne   leave
    lwz   r0, 0x08(r10)
    cmplw r0, r7
    beq   leave
    lwz   r9, 0x29C(r6)
    lwz   r0, 0x28(r10)
    subf  r0, r0, r9
    cmplwi r0, 300                  # LEASE_FRAMES, also catches an issue frame ahead of the counter
    bgt   expired

# G1: the HUD exists
    li    r5, 1
    lis   r3, SAMUS_HUD@ha
    lwz   r3, SAMUS_HUD@l(r3)
    bl    require_pointer           # r3 = CSamusHud up to G4
# G2: memo window and text pane exist (the memo timer only runs with both)
    li    r5, 2
    lwz   r0, 0x228(r3)
    cmpwi r0, 0
    beq   gates_done
    lwz   r0, 0x22C(r3)
    cmpwi r0, 0
    beq   gates_done
# G3: no memo up: timer 0.0 (it never goes negative). The client also checks that the HUD no longer holds the text
# buffer before it writes the next text; the hook itself never changes the text.
    li    r5, 3
    lwz   r0, MEMO_TIMER(r3)
    cmpwi r0, 0
    bne   gates_done
# G4: no active message and no deferred hint memo (the call would cancel it)
    li    r5, 4
    lbz   r0, 0x614(r3)
    lwz   r4, 0x46C(r3)
    or.   r0, r0, r4
    bne   gates_done
# G5 (T55 H5): no cinematic camera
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
# G6 (T55 H7): normal state, load finished, no transition
    li    r5, 6
    lwz   r0, 0x2B4(r6)
    lwz   r3, 0x354(r6)
    or.   r0, r0, r3
    bne   gates_done
    lwz   r0, 0x2B8(r6)
    cmpwi r0, 6
    bne   gates_done
# G7 (T55 H8): no cutscene being skipped
    li    r5, 7
    lis   r3, SKIP_POINTER@ha
    lwz   r3, SKIP_POINTER@l(r3)
    bl    require_pointer
    lbz   r0, 0x12C(r3)
    andi. r0, r0, 0x20
    bne   gates_done
    li    r5, 0

gates_done:
    stw   r5, 0x10(r10)
    cmpwi r5, 0
    bne   done                      # the request waits for its gates until the lease ends

# Consume: result and frame before the ID, all before the call. One ID is shown at most once.
    li    r0, 1                     # RESULT_SHOWN
    stw   r0, 0x0C(r10)
    stw   r9, 0x14(r10)
    stw   r7, 0x08(r10)
    dcbst 0, r10
# Length: the last unit is made NUL, so the scan always ends inside the buffer (at most 127 characters). r4 = length
    li    r0, 0
    sth   r0, 0x13E(r10)
    addi  r11, r10, 0x3E
scan_text:
    lhzu  r0, 2(r11)
    cmpwi r0, 0
    bne   scan_text
    addi  r12, r10, 0x40
    subf  r4, r12, r11
    srwi  r4, r4, 1

# wstring {buffer, no rep, length}: the HUD only copies the pointer
    stw   r12, 0x08(r1)
    stw   r0, 0x0C(r1)              # r0 is 0 after the scan
    stw   r4, 0x10(r1)
# SHudMemoInfo: the fields a type 0 memo reads (T63 static check: 0x00, 0x04, 0x0C, 0x10, 0x14, 0xE0)
    stw   r0, 0x1C(r1)              # +0x04 type 0
    stw   r0, 0xF8(r1)              # +0xE0 0
    lwz   r3, 0x2C(r10)             # duration, float bits: 1.0 ... 10.0, anything else 4.0
    addis r0, r3, -0x3F80
    lis   r4, 0x01A0
    cmplw r0, r4
    ble   duration_ok
    lis   r3, 0x4080
duration_ok:
    stw   r3, 0x18(r1)              # +0x00 time
    li    r0, 1
    stw   r0, 0x24(r1)              # +0x0C 1: the pane gets this buffer, not a heap copy with a prefix
    stw   r0, 0x28(r1)              # +0x10 reveal the text
    lis   r0, 0x3F99
    ori   r0, r0, 0x999A
    stw   r0, 0x2C(r1)              # +0x14 text scale 1.2, as the game's own memos
    addi  r3, r1, 0x08
    addi  r4, r1, 0x18
    bl    DISPLAY_HUD_MEMO
    b     leave

expired:
    li    r0, 2                     # RESULT_EXPIRED
    stw   r0, 0x0C(r10)
    stw   r7, 0x08(r10)
done:
    dcbst 0, r10
leave:
    lwz   r0, 0x114(r1)
    mtlr  r0
    addi  r1, r1, 0x110
    blr

# r3 = pointer. Returns if it is word aligned and in MEM1 below 0x817F0000 (the largest offset used is 0x614),
# otherwise the gates end with the gate in r5. Changes r0 and r4 (addi with r0 would read 0, not r0).
require_pointer:
    andi. r0, r3, 3
    bne   gates_done
    srwi  r4, r3, 16
    addi  r4, r4, -0x8000
    cmplwi r4, 0x17F
    bltlr
    b     gates_done
