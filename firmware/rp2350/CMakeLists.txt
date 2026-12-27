cmake_minimum_required(VERSION 3.13)

set(CMAKE_C_STANDARD 11)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

if(DEFINED PICO_SDK_PATH)
    include(${PICO_SDK_PATH}/external/pico_sdk_import.cmake)
elseif(DEFINED ENV{PICO_SDK_PATH})
    include($ENV{PICO_SDK_PATH}/external/pico_sdk_import.cmake)
else()
    message(FATAL_ERROR "Set PICO_SDK_PATH to a Pico SDK checkout")
endif()

project(openhidbus_rp2350 C CXX ASM)

pico_sdk_init()

add_executable(openhidbus_rp2350
    src/main.c
    src/usb_descriptors.c
)

target_include_directories(openhidbus_rp2350 PRIVATE
    ${CMAKE_CURRENT_LIST_DIR}/src
)

target_link_libraries(openhidbus_rp2350
    pico_stdlib
    hardware_i2c
    hardware_spi
    hardware_watchdog
    pico_unique_id
    tinyusb_device
)


pico_enable_stdio_usb(openhidbus_rp2350 0)
pico_enable_stdio_uart(openhidbus_rp2350 0)
pico_add_extra_outputs(openhidbus_rp2350)
