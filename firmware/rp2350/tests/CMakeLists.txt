# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

cmake_minimum_required(VERSION 3.13)
project(openhidbus_i2c_probe_tests C)

enable_testing()
add_executable(test_i2c_probe test_i2c_probe.c ../src/i2c_probe.c)
set_target_properties(test_i2c_probe PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON)
add_test(NAME i2c_probe COMMAND test_i2c_probe)
add_executable(test_hid_output test_hid_output.c ../src/hid_output.c)
set_target_properties(test_hid_output PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON)
add_test(NAME hid_output COMMAND test_hid_output)
find_package(Python3 COMPONENTS Interpreter QUIET)
if(Python3_Interpreter_FOUND)
    add_test(NAME usb_descriptor COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_LIST_DIR}/test_usb_descriptor.py)
endif()
