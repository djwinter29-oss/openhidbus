# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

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

if(DEFINED FREERTOS_KERNEL_PATH)
    set(FREERTOS_KERNEL_PATH_VALUE "${FREERTOS_KERNEL_PATH}")
elseif(DEFINED ENV{FREERTOS_KERNEL_PATH})
    set(FREERTOS_KERNEL_PATH_VALUE "$ENV{FREERTOS_KERNEL_PATH}")
else()
    set(FREERTOS_KERNEL_PATH_VALUE "${CMAKE_CURRENT_LIST_DIR}/third_party/FreeRTOS-Kernel")
endif()

project(openhidbus C CXX ASM)

pico_sdk_init()

option(OHBP_EXPERIMENTAL_GPIO_PROBE "Enable unvalidated GPIO I2C address probes" OFF)

if(PICO_BOARD STREQUAL "pico")
    set(OHBP_TARGET openhidbus_rp2040)
    set(OHBP_BOARD_NAME "Pico")
    set(OHBP_MCU_NAME "RP2040")
    set(OHBP_USB_PRODUCT_NAME "OpenHIDBus RP2040")
elseif(PICO_BOARD STREQUAL "pico2")
    set(OHBP_TARGET openhidbus_rp2350)
    set(OHBP_BOARD_NAME "Pico 2")
    set(OHBP_MCU_NAME "RP2350")
    set(OHBP_USB_PRODUCT_NAME "OpenHIDBus RP2350")
else()
    message(FATAL_ERROR "Supported boards are PICO_BOARD=pico (RP2040) and pico2 (RP2350)")
endif()

set(FREERTOS_KERNEL_PATH "${FREERTOS_KERNEL_PATH_VALUE}" CACHE PATH
    "Path to the pinned FreeRTOS-Kernel checkout")
set(FREERTOS_CONFIG_FILE_DIRECTORY "${CMAKE_CURRENT_LIST_DIR}/src/integration/freertos")
include("${FREERTOS_KERNEL_PATH}/portable/ThirdParty/GCC/RP2040/FreeRTOS_Kernel_import.cmake")

add_executable(${OHBP_TARGET}
    src/main.c
    src/app/usb/hid_output.c
    src/app/usb/usb_descriptors.c
    src/app/usb/usb_task.c
    src/drivers/i2c/i2c_probe.c
    src/platform/board.c
)

if(OHBP_EXPERIMENTAL_GPIO_PROBE)
    target_compile_definitions(${OHBP_TARGET} PRIVATE OHBP_EXPERIMENTAL_GPIO_PROBE=1)
endif()

target_compile_definitions(${OHBP_TARGET} PRIVATE
    OHBP_BOARD_NAME="${OHBP_BOARD_NAME}"
    OHBP_MCU_NAME="${OHBP_MCU_NAME}"
    OHBP_USB_PRODUCT_NAME="${OHBP_USB_PRODUCT_NAME}"
)

target_include_directories(${OHBP_TARGET} PRIVATE
    ${CMAKE_CURRENT_LIST_DIR}/src
    ${CMAKE_CURRENT_LIST_DIR}/src/integration/freertos
)

target_link_libraries(${OHBP_TARGET}
    pico_stdlib
    hardware_i2c
    hardware_spi
    hardware_watchdog
    pico_unique_id
    tinyusb_device
    FreeRTOS-Kernel-Static
)


pico_enable_stdio_usb(${OHBP_TARGET} 0)
pico_enable_stdio_uart(${OHBP_TARGET} 0)
pico_add_extra_outputs(${OHBP_TARGET})
