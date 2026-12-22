@ Runs before anything else in the firmware.  ARM code, assembled for address AT, with SLOT = this build's 16 bytes in flash.
@ It uses the bootloader's own flash routines, which are still in memory at this point.
@
@   note says GOOD   -> start the firmware
@   note is blank    -> first start: write TRY1, start the firmware
@   anything else    -> it was tried before and never confirmed: erase the header of copy 2, so that every later start uses
@                       the factory copy, then load and start the factory copy right now
@
@ So a build that hangs needs nothing but pulling the plug.
      push {r4,r5,r6,lr}
      ldr r4,=0x106000        @ buffer
      ldr r5,=SLOT
      mov r0,r5
      mov r1,r4
      mov r2,#16
      ldr r6,=0x10caec        @ read(flash, memory, length)
      blx r6
      ldr r0,[r4,#4]
      ldr r1,=0x444f4f47      @ "GOOD"
      cmp r0,r1
      beq go
      ldr r0,[r4]
      cmn r0,#1               @ blank?
      bne revert
      ldr r0,=0x31595254      @ "TRY1"
      str r0,[r4,#16]
      mov r0,r5
      add r1,r4,#16
      mov r2,#4
      ldr r6,=0x10cb5c        @ write(flash, memory, length)
      blx r6
    go:
      pop {r4,r5,r6,lr}
      b 0x1000020             @ the firmware's own start
    revert:
      mov r0,#0x79000
      ldr r6,=0x10cbdc        @ erase 4 KB
      blx r6
      mov r0,#0xe000
      mov r1,r4
      mov r2,#32
      ldr r6,=0x10caec
      blx r6
      ldr r2,[r4,#0x14]       @ length of the factory firmware
      mov r0,#0x10000
      mov r1,#0x1000000
      blx r6
      mov r0,#0
      mcr p15,0,r0,c7,c5,0    @ forget cached instructions
      pop {r4,r5,r6,lr}
      b 0x1000020
      .ltorg
