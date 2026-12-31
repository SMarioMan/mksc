# Configuration
TITLE			:= MARIO KART
GAME_CODE		:= AMKE
MAKER_CODE		:= 01
REVISION		:= 0
ROM				:= mksc.gba

# Tools
BIN_DIR			:= $(DEVKITARM)/bin
# If DEVKITARM is not set will default to installed /bin/./arm-none-eabi-__;
PREFIX			:= arm-none-eabi-
CPP				:= $(BIN_DIR)/./$(PREFIX)cpp
OBJCOPY 		:= $(BIN_DIR)/./$(PREFIX)objcopy
LD 				:= $(BIN_DIR)/./$(PREFIX)ld
AS 			    := $(BIN_DIR)/./$(PREFIX)as
NM				:= $(BIN_DIR)/./$(PREFIX)nm
SHA1			:= $(shell { command -v sha1sum || command -v shasum; } 2>/dev/null) -c
FIX				:= tools/gbafix/./gbafix
GFX				:= tools/gbagfx/./gbagfx
SHELL			:= /bin/bash -o pipefail
OLD_AGBCC		:= tools/agbcc/bin/./old_agbcc
AGBCC			:= tools/agbcc/bin/./agbcc -fprologue-bugfix
AIF2PCM   		:= tools/aif2pcm/./aif2pcm
BIN2S			:= tools/bin2s/./bin2s

# Flags
ASFLAGS			:= -mcpu=arm7tdmi -I include -I.
CFLAGS			:= -mthumb-interwork -Wimplicit -Wparentheses -O2
CPPFLAGS		:= -I tools/agbcc -I tools/agbcc/include -I lib -iquote include -nostdinc
LDFLAGS			= -L../tools/agbcc/lib -L../lib/libunk -lgcc -lc -lunk --just-symbols=../symbols.txt

# Files
ELF = $(ROM:.gba=.elf)
MAP = $(ROM:.gba=.map)
SYMS= $(ROM:.gba=.sym)
OBJ_DIR := build
LD_SCRIPT := ld_script.ld
SYMBOL_FILE := symbols.txt
COMPARE_TARGET := compare

ifeq ($(RING),1)
RING_MUSIC ?= normal
RING_SUNSET_ART ?= japanese
RING_JP_BC2 ?= 1
RING_MUSIC_RESTORE ?= 1
ifneq ($(filter-out normal shared,$(RING_MUSIC)),)
$(error RING_MUSIC must be normal or shared)
endif
ifneq ($(filter-out original japanese us jp,$(RING_SUNSET_ART)),)
$(error RING_SUNSET_ART must be original/us or japanese/jp)
endif
ifneq ($(filter japanese jp,$(RING_SUNSET_ART)),)
CPPFLAGS += -DMKSC_RING_JAPANESE_SUNSET=1 -DMKSC_RING_DEFAULT_JP_SUNSET=1
ASFLAGS += --defsym MKSC_RING_JAPANESE_SUNSET=1
else
CPPFLAGS += -DMKSC_RING_DEFAULT_JP_SUNSET=0
endif
ifeq ($(RING_JP_BC2),1)
CPPFLAGS += -DMKSC_RING_JP_BC2=1
endif
CPPFLAGS += -DMKSC_RING_FAST_MIXER=1
ASFLAGS += --defsym MKSC_RING_FAST_MIXER=1
ifeq ($(RING_MUSIC_RESTORE),1)
RING_AUDIO_FREQ ?= 21024
ifeq ($(filter $(RING_AUDIO_FREQ),10512 13379 15768 18157 21024),)
$(error RING_AUDIO_FREQ must be 10512, 13379, 15768, 18157, or 21024)
endif
CPPFLAGS += -DMKSC_RING_MUSIC_RESTORE=1 -DMKSC_RING_AUDIO_FREQ=$(RING_AUDIO_FREQ)
ASFLAGS += --defsym MKSC_RING_MUSIC_RESTORE=1
endif
ifeq ($(RING_N64_VOICES),1)
CPPFLAGS += -DMKSC_RING_N64_VOICES=1
ASFLAGS += --defsym MKSC_RING_N64_VOICES=1 -I sound
endif
ifeq ($(RING_UNLOCK_ALL),1)
CPPFLAGS += -DMKSC_UNLOCK_ALL=1
ASFLAGS += --defsym MKSC_UNLOCK_ALL=1
endif
ifneq ($(RING_BUILD_HASH),)
CPPFLAGS += -DMKSC_RING_BUILD_HASH=\"$(RING_BUILD_HASH)\"
endif
ROM := mksc-ring.gba
COMPARE_TARGET :=
OBJ_DIR := build-ring
CPPFLAGS += -DMKSC_RING=1 -DMKSC_RING_BOOT=$(or $(RING_BOOT),0) -I$(OBJ_DIR)
ifeq ($(RING_MUSIC),shared)
CPPFLAGS += -DMKSC_RING_MUSIC_SHARED=1
endif
ifneq ($(RING_DEFAULTS),)
CPPFLAGS += $(RING_DEFAULTS)
endif
ASFLAGS += --defsym MKSC_RING=1
ifeq ($(RING_SINGLEPAK_BOOT),1)
CPPFLAGS += -DMKSC_RING_SINGLEPAK_BOOT=1
ASFLAGS += --defsym MKSC_RING_SINGLEPAK_BOOT=1
endif
LD_SCRIPT := build-ring/ld_script.ld
SYMBOL_FILE := build-ring/symbols.txt
endif

C_SUBDIR = src
ASM_SUBDIR = asm
SOUND_SUBDIR = sound
DATA_SRC_SUBDIR = src/data
# DATA_ASM_SUBDIR = data
DATA_SUBDIR = data
GFX_SUBDIR = gfx

C_BUILDDIR = $(OBJ_DIR)/$(C_SUBDIR)
ASM_BUILDDIR = $(OBJ_DIR)/$(ASM_SUBDIR)
SOUND_BUILDDIR = $(OBJ_DIR)/$(SOUND_SUBDIR)
# DATA_ASM_BUILDDIR = $(OBJ_DIR)/$(DATA_ASM_SUBDIR)
DATA_BUILDDIR = $(OBJ_DIR)/$(DATA_SUBDIR)
GFX_BUILDDIR = $(OBJ_DIR)/$(GFX_SUBDIR)

C_SRCS := $(wildcard $(C_SUBDIR)/*.c $(C_SUBDIR)/*/*.c $(C_SUBDIR)/*/*/*.c)
C_OBJS := $(patsubst $(C_SUBDIR)/%.c,$(C_BUILDDIR)/%.o,$(C_SRCS))
C_DEPS := $(patsubst $(C_SUBDIR)/%.c,$(C_BUILDDIR)/%.d,$(C_SRCS))

ASM_SRCS := $(wildcard $(ASM_SUBDIR)/*.s)
ASM_OBJS := $(patsubst $(ASM_SUBDIR)/%.s,$(ASM_BUILDDIR)/%.o,$(ASM_SRCS))

SOUND_SRCS := $(wildcard $(SOUND_SUBDIR)/*.s $(SOUND_SUBDIR)/*/*.s $(SOUND_SUBDIR)/*/*/*.s)
SOUND_OBJS := $(patsubst $(SOUND_SUBDIR)/%.s,$(SOUND_BUILDDIR)/%.o,$(SOUND_SRCS))

SOUND_AIFS := $(wildcard $(SOUND_SUBDIR)/*.aif $(SOUND_SUBDIR)/*/*.aif $(SOUND_SUBDIR)/*/*/*.aif)
SOUND_AIF_OBJS := $(patsubst $(SOUND_SUBDIR)/%.aif,$(SOUND_BUILDDIR)/%.o,$(SOUND_AIFS))

DATA_BINS := $(wildcard $(DATA_SUBDIR)/*.bin)
DATA_OBJS := $(patsubst $(DATA_SUBDIR)/%.bin,$(DATA_BUILDDIR)/%.o,$(DATA_BINS))

OBJS     := $(C_OBJS) $(ASM_OBJS) $(DATA_OBJS) $(SOUND_OBJS) $(SOUND_AIF_OBJS)
OBJS_REL := $(patsubst $(OBJ_DIR)/%,%,$(OBJS))

SUBDIRS  := $(sort $(dir $(OBJS)))

$(shell mkdir -p $(SUBDIRS))

define bin2o
	$(BIN2S) -H $(@).h $< | $(AS) -o $(@)
endef

# Rules
.PHONY: tools libraries rom clean progress

rom: tools libraries $(ROM) $(COMPARE_TARGET) $(SYMS)
 
compare: $(ROM)
	@$(SHA1) rom.sha1

progress: $(MAP)
	@perl tools/calcrom.pl $(MAP)

libraries:
	@$(MAKE) -C lib/libunk

clean:
	$(MAKE) clean -C tools/aif2pcm
	$(MAKE) clean -C tools/bin2s
	$(MAKE) clean -C tools/gbafix
	rm -f $(ROM) $(ELF) $(MAP) $(SYMS)
	rm -r build/*
	$(MAKE) -C lib/libunk clean

tools:
	@$(MAKE) -C tools/aif2pcm
	@$(MAKE) -C tools/bin2s
	@$(MAKE) -C tools/gbafix

$(OBJ_DIR)/src/agbbackup/%.o : src/agbbackup/%.c
	@$(CPP) -MMD -MT $@ $(CPPFLAGS) $< -o $(OBJ_DIR)/src/agbbackup/$*.i
	@$(OLD_AGBCC) $(OBJ_DIR)/src/agbbackup/$*.i $(CFLAGS) -O1 -o $(OBJ_DIR)/src/agbbackup/$*.s
	@echo -e ".text\n\t.align\t2, 0\n" >> $(OBJ_DIR)/src/agbbackup/$*.s
	$(AS) $(ASFLAGS) -o $@ $(OBJ_DIR)/src/agbbackup/$*.s

$(C_BUILDDIR)/mp2000/%.o : $(C_SUBDIR)/mp2000/%.c
	@$(CPP) -MMD -MT $@ $(CPPFLAGS) $< -o $(OBJ_DIR)/src/mp2000/$*.i
	@$(OLD_AGBCC) $(OBJ_DIR)/src/mp2000/$*.i $(CFLAGS) -o $(OBJ_DIR)/src/mp2000/$*.s
	@echo -e ".text\n\t.align\t2, 0\n" >> $(OBJ_DIR)/src/mp2000/$*.s
	$(AS) $(ASFLAGS) -o $@ $(OBJ_DIR)/src/mp2000/$*.s

ifeq ($(RING),1)
RING_FAST_MODE := -mthumb
RING_FAST_OPT := -O3
RING_REORDER_FLAG :=
RING_WARN_FLAGS :=
$(C_BUILDDIR)/ringLink.o: RING_FAST_OPT := -O2
# Only ringSave.o needs -fno-toplevel-reorder (CoreEnd address ordering for NOR RAM-copy).
# All other RING=1 C files are fully relocatable, so dropping it lets GCC omit dead
# out-of-line copies of inlined static helpers and optimize/inline more freely.
$(C_BUILDDIR)/ringSave.o: RING_REORDER_FLAG := -fno-toplevel-reorder
$(C_BUILDDIR)/ringLink.o $(C_BUILDDIR)/ringColor.o $(C_BUILDDIR)/ringSave.o $(C_BUILDDIR)/ringSettings.o $(C_BUILDDIR)/ringOptions.o $(C_BUILDDIR)/ringTimeTrial.o $(C_BUILDDIR)/ringBattleAi.o $(C_BUILDDIR)/ringAutoDrive.o $(C_BUILDDIR)/ringGhostArchive.o $(C_BUILDDIR)/ringGhostWorld.o $(C_BUILDDIR)/ringMirror.o $(C_BUILDDIR)/ringRumble.o $(C_BUILDDIR)/ringSinglePak.o $(C_BUILDDIR)/ringTarget.O3.o $(C_BUILDDIR)/ringProjection.O3.o $(C_BUILDDIR)/ringSoundControl.O3.o $(C_BUILDDIR)/ringIdentity.O3.o $(C_BUILDDIR)/ringMap.O3.o $(C_BUILDDIR)/battleBalloons.o : RING_WARN_FLAGS := -Wall -Wextra -Wshadow -Wundef -Wuninitialized -Wno-unused-parameter -Werror
# Ring renderer/target hot paths use the optimizing toolchain.
# The clean matching build continues to use agbcc and its native byte layout.
$(C_BUILDDIR)/mp2000/m4a.o : $(C_SUBDIR)/mp2000/m4a.c Makefile
	@$(CPP) -MMD -MT $@ $(CPPFLAGS) $< -o $(OBJ_DIR)/src/mp2000/m4a.i
	$(BIN_DIR)/./$(PREFIX)gcc -mcpu=arm7tdmi $(RING_FAST_MODE) -mthumb-interwork $(RING_FAST_OPT) -fwrapv $(RING_REORDER_FLAG) -fno-strict-aliasing -ffreestanding -std=gnu89 -Wa,--defsym,MKSC_RING=1 -x cpp-output -c $(OBJ_DIR)/src/mp2000/m4a.i -o $@
$(C_BUILDDIR)/ringLink.o $(C_BUILDDIR)/ringColor.o $(C_BUILDDIR)/ringSave.o $(C_BUILDDIR)/ringSettings.o $(C_BUILDDIR)/ringOptions.o $(C_BUILDDIR)/ringTimeTrial.o $(C_BUILDDIR)/ringBattleAi.o $(C_BUILDDIR)/ringAutoDrive.o $(C_BUILDDIR)/ringGhostArchive.o $(C_BUILDDIR)/ringGhostWorld.o $(C_BUILDDIR)/ringMirror.o $(C_BUILDDIR)/ringRumble.o $(C_BUILDDIR)/ringSinglePak.o $(C_BUILDDIR)/ringTarget.O3.o $(C_BUILDDIR)/ringProjection.O3.o $(C_BUILDDIR)/ringSoundControl.O3.o $(C_BUILDDIR)/ringIdentity.O3.o $(C_BUILDDIR)/ringMap.O3.o $(C_BUILDDIR)/soundQueries.o $(C_BUILDDIR)/collision.o $(C_BUILDDIR)/actor.o $(C_BUILDDIR)/ghostInput.o $(C_BUILDDIR)/scriptActor.o $(C_BUILDDIR)/battleBalloons.o $(C_BUILDDIR)/save.o $(C_BUILDDIR)/flashStorage.o $(C_BUILDDIR)/oam.O3.o $(C_BUILDDIR)/dmaQueue.o $(C_BUILDDIR)/actorList.O3.o $(C_BUILDDIR)/list.o $(C_BUILDDIR)/script.o $(C_BUILDDIR)/map.o $(C_BUILDDIR)/palette.o $(C_BUILDDIR)/frameHeap.o $(C_BUILDDIR)/track.o $(C_BUILDDIR)/main.o $(C_BUILDDIR)/camera.o : $(C_BUILDDIR)/%.o : $(C_SUBDIR)/%.c Makefile
	@$(CPP) -MMD -MT $@ $(CPPFLAGS) $< -o $(C_BUILDDIR)/$*.i
	$(BIN_DIR)/./$(PREFIX)gcc -mcpu=arm7tdmi $(RING_FAST_MODE) -mthumb-interwork $(RING_FAST_OPT) $(RING_WARN_FLAGS) -fwrapv $(RING_REORDER_FLAG) -fno-strict-aliasing -ffreestanding -std=gnu89 -Wa,--defsym,MKSC_RING=1 -x cpp-output -c $(C_BUILDDIR)/$*.i -o $@
endif

$(C_BUILDDIR)/%.O3.o : $(C_SUBDIR)/%.O3.c
	@$(CPP) -MMD -MT $@ $(CPPFLAGS) $< -o $(C_BUILDDIR)/$*.i
	@$(AGBCC) $(C_BUILDDIR)/$*.i $(CFLAGS) -O3 -o $(C_BUILDDIR)/$*.s
	@echo -e ".text\n\t.align\t2, 0\n" >> $(C_BUILDDIR)/$*.s
	@sed -i -e 's/\.align\t2/\.align\t2, 0/' $(C_BUILDDIR)/$*.s
	$(AS) $(ASFLAGS) -o $@ $(C_BUILDDIR)/$*.s

$(C_BUILDDIR)/%.o : $(C_SUBDIR)/%.c
	@$(CPP) -MMD -MT $@ $(CPPFLAGS) $< -o $(C_BUILDDIR)/$*.i
	@$(AGBCC) $(C_BUILDDIR)/$*.i $(CFLAGS) -o $(C_BUILDDIR)/$*.s
	@echo -e ".text\n\t.align\t2, 0\n" >> $(C_BUILDDIR)/$*.s
	@sed -i -e 's/\.align\t2/\.align\t2, 0/' $(C_BUILDDIR)/$*.s
	$(AS) $(ASFLAGS) -o $@ $(C_BUILDDIR)/$*.s

$(SOUND_BUILDDIR)/%.o: $(SOUND_SUBDIR)/%.aif
	$(AIF2PCM) $< $(patsubst %.o,%,$@)
	$(BIN2S) -H $(@).h $(patsubst %.o,%,$@) | $(AS) -o $(@)

$(SOUND_BUILDDIR)/%.o: $(SOUND_SUBDIR)/%.s
	$(AS) $(ASFLAGS) -o $@ $<

$(ASM_BUILDDIR)/%.o: $(ASM_SUBDIR)/%.s
	$(AS) $(ASFLAGS) -o $@ $<

ifeq ($(RING),1)
$(OBJ_DIR)/ringBootloader.mb: tools/ring/bootloader/crt0.s tools/ring/bootloader/main.c tools/ring/bootloader/link.ld
	$(BIN_DIR)/./$(PREFIX)as -mcpu=arm7tdmi -o $(OBJ_DIR)/ringBootloader_crt0.o tools/ring/bootloader/crt0.s
	$(BIN_DIR)/./$(PREFIX)gcc -mcpu=arm7tdmi -mthumb -mthumb-interwork -Os -fno-jump-tables -ffreestanding -fno-builtin -c tools/ring/bootloader/main.c -o $(OBJ_DIR)/ringBootloader_main.o
	$(BIN_DIR)/./$(PREFIX)ld -T tools/ring/bootloader/link.ld -o $(OBJ_DIR)/ringBootloader.elf $(OBJ_DIR)/ringBootloader_crt0.o $(OBJ_DIR)/ringBootloader_main.o
	$(OBJCOPY) -O binary $(OBJ_DIR)/ringBootloader.elf $@
	$(FIX) $@ -p -t"MKSC RING" -cAMKE -m01 -r0 --silent

$(OBJ_DIR)/singlepak-chars.inc: data/characterTiles.bin tools/ring/generate_singlepak_sprites.py
	python3 tools/ring/generate_singlepak_sprites.py --char-tiles data/characterTiles.bin --output $(OBJ_DIR)

$(OBJ_DIR)/ringColorLutGBP.bin $(OBJ_DIR)/ringColorLutDS.bin: tools/ring/generate_color_luts.py
	python3 tools/ring/generate_color_luts.py --output-dir $(OBJ_DIR)

$(OBJ_DIR)/singlepakChildPatch.bin: tools/ring/singlepak_child/crt0.s tools/ring/singlepak_child/main.c tools/ring/singlepak_child/link.ld
	$(BIN_DIR)/./$(PREFIX)as -mcpu=arm7tdmi -o $(OBJ_DIR)/singlepak_child_crt0.o tools/ring/singlepak_child/crt0.s
	$(BIN_DIR)/./$(PREFIX)gcc -mcpu=arm7tdmi -mthumb -mthumb-interwork -Os -fomit-frame-pointer -fno-jump-tables -ffreestanding -fno-builtin -c tools/ring/singlepak_child/main.c -o $(OBJ_DIR)/singlepak_child_main.o
	$(BIN_DIR)/./$(PREFIX)ld -T tools/ring/singlepak_child/link.ld -o $(OBJ_DIR)/singlepakChildPatch.elf $(OBJ_DIR)/singlepak_child_crt0.o $(OBJ_DIR)/singlepak_child_main.o
	$(OBJCOPY) -O binary $(OBJ_DIR)/singlepakChildPatch.elf $@

$(OBJ_DIR)/singlepakChildStats.bin: tools/ring/singlepak_child/stats.c tools/ring/singlepak_child/stats.ld
	$(BIN_DIR)/./$(PREFIX)gcc -mcpu=arm7tdmi -mthumb -mthumb-interwork -Os -fomit-frame-pointer -fno-jump-tables -ffreestanding -fno-builtin -c tools/ring/singlepak_child/stats.c -o $(OBJ_DIR)/singlepak_child_stats.o
	$(BIN_DIR)/./$(PREFIX)ld -T tools/ring/singlepak_child/stats.ld -o $(OBJ_DIR)/singlepakChildStats.elf $(OBJ_DIR)/singlepak_child_stats.o
	$(OBJCOPY) -O binary $(OBJ_DIR)/singlepakChildStats.elf $@

$(OBJ_DIR)/asm/ringBootloaderData.o: $(if $(filter 1,$(RING_SINGLEPAK_BOOT)),$(OBJ_DIR)/ringBootloader.mb) $(OBJ_DIR)/singlepak-chars.inc $(OBJ_DIR)/singlepakChildPatch.bin $(OBJ_DIR)/singlepakChildStats.bin $(OBJ_DIR)/ringColorLutGBP.bin $(OBJ_DIR)/ringColorLutDS.bin

$(OBJ_DIR)/retro-battle.stamp: baserom.gba tools/ring/restore_battle_assets.py tools/ring/fixtures/snes-battle-restoration.bps tools/ring/restore_sunset_assets.py tools/ring/fixtures/japanese-sunset-art.bps tools/ring/restore_jp_bc2.py tools/ring/fixtures/japanese-bc2-layout.bps
	python3 tools/ring/restore_battle_assets.py --rom baserom.gba --output $(OBJ_DIR) $(if $(filter japanese,$(RING_SUNSET_ART)),--japanese-sunset) $(if $(filter 1,$(RING_JP_BC2)),--jp-bc2)
	@touch $@

$(OBJ_DIR)/data/courseData.o: $(OBJ_DIR)/retro-battle.stamp
	$(BIN2S) -H $(@).h $(OBJ_DIR)/courseData.bin | $(AS) -o $(@)

$(OBJ_DIR)/mbChild.bin: data/mbChild.bin tools/ring/compress_mbchild.py
	python3 tools/ring/compress_mbchild.py --input $< --output $@

$(OBJ_DIR)/data/mbChild.o: $(OBJ_DIR)/mbChild.bin
	$(BIN2S) -H $(@).h $< | $(AS) -o $(@)

$(OBJ_DIR)/asm/ringBattleData.o: $(OBJ_DIR)/retro-battle.stamp
$(C_BUILDDIR)/ringSettings.o: $(OBJ_DIR)/retro-battle.stamp
endif

$(DATA_BUILDDIR)/%.o : $(DATA_SUBDIR)/%.bin
	@echo $(notdir $<)
	@$(bin2o)

$(ELF): $(OBJS) $(LD_SCRIPT) $(SYMBOL_FILE)
	cd $(OBJ_DIR) && $(LD) -Map ../$(MAP) -T ../$(LD_SCRIPT) -o ../$@ $(filter-out --just-symbols=../symbols.txt,$(LDFLAGS)) --just-symbols=../$(SYMBOL_FILE) $(OBJS_REL)

$(MAP): rom

$(SYMS): $(ELF)
	$(NM) -Ung $< > $@

$(ROM): $(ELF)
	$(OBJCOPY) -O binary $< $@
	$(FIX) $@ -p -t"$(TITLE)" -c$(GAME_CODE) -m$(MAKER_CODE) -r$(REVISION) --silent

ifeq ($(RING_MUSIC_RESTORE),1)
ifeq ($(RING),1)
RING_MUSIC_MAX_RATE ?= 26280
$(OBJ_DIR)/restored-banks.s $(OBJ_DIR)/restored-samples.bin: data/restored-audio/manifest.json data/restored-audio/samples.bin tools/ring/generate_dual_audio.py
	python3 tools/ring/generate_dual_audio.py --input-dir data/restored-audio --output $(OBJ_DIR)/restored-banks.s --samples-output $(OBJ_DIR)/restored-samples.bin --map-output $(OBJ_DIR)/restored-samples-map.json --max-rate $(RING_MUSIC_MAX_RATE)
$(OBJ_DIR)/asm/ringRestoredAudio.o: $(OBJ_DIR)/restored-samples.bin $(OBJ_DIR)/restored-banks.s
endif
ifeq ($(RING_N64_VOICES),1)
$(OBJ_DIR)/asm/ringN64Voices.o: $(OBJ_DIR)/n64-voices.s $(OBJ_DIR)/n64-voices.bin
endif
endif

-include $(C_DEPS)

# The OAM renderer embeds this assembly through asm_unified.
$(C_BUILDDIR)/oam.O3.o: nonmatching/text0802F6BC.s

$(C_BUILDDIR)/camera.o: nonmatching/ringCamera.s nonmatching/camProjectActor.s

$(ASM_BUILDDIR)/m4a_1.o: Makefile

ifeq ($(RING),1)
$(OBJ_DIR)/ringIdentityArt.h: baserom.gba tools/ring/generate_identity_art.py tools/ring/font.py
	python3 tools/ring/generate_identity_art.py --rom baserom.gba --output $@

$(C_BUILDDIR)/ringIdentity.O3.o: $(OBJ_DIR)/ringIdentityArt.h

$(OBJ_DIR)/ringMirrorArt.inc: data/mirrorBadge.png tools/ring/generate_mirror_art.py
	python3 tools/ring/generate_mirror_art.py --input data/mirrorBadge.png --output $@

$(C_BUILDDIR)/ringMirror.o: $(OBJ_DIR)/ringMirrorArt.inc
endif
