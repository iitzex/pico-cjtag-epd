cmake_minimum_required(VERSION 3.13)

# Pull in the Raspberry Pi Pico SDK (must be before project()).
include(pico_sdk_import.cmake)

project(cjtagctl C CXX ASM)

set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)

# Default to the classic Pico (RP2040). Override with -DPICO_BOARD=pico2.
set(PICO_BOARD pico CACHE STRING "Pico board type")

pico_sdk_init()

add_executable(cjtagctl
    firmware/main.c
    firmware/cli.c
    firmware/cjtag.c
    firmware/cjtag_pio.c
    firmware/tap.c
    firmware/usb_lowpower.c
)

pico_generate_pio_header(cjtagctl ${CMAKE_CURRENT_LIST_DIR}/firmware/cjtag_oscan1.pio)

target_link_libraries(cjtagctl
    pico_stdlib
    hardware_gpio
    hardware_clocks
    hardware_pio
)

target_compile_options(cjtagctl PRIVATE -Wall -Wextra)

# Command line over USB CDC. UART is disabled so the default UART pins stay
# free and there is only one obvious way to talk to the board.
pico_enable_stdio_usb(cjtagctl 1)
pico_enable_stdio_uart(cjtagctl 0)

pico_add_extra_outputs(cjtagctl)
