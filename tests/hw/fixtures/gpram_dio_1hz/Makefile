CC := arm-none-eabi-gcc
CFLAGS ?= -mcpu=cortex-m3 -mthumb -mfloat-abi=soft -O0 -g3 \
          -ffreestanding -fno-common -ffunction-sections -fdata-sections \
          -Wall -Wextra
LDFLAGS ?= -nostdlib -T gpram.ld -Wl,--gc-sections \
           -Wl,-Map=build/gpram_dio_1hz.map

TARGET := build/gpram_dio_1hz.elf

all: $(TARGET)

$(TARGET): gpram_dio_1hz.c gpram.ld | build
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ gpram_dio_1hz.c

build:
	mkdir -p build

clean:
	rm -rf build

.PHONY: all clean
