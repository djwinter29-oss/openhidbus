// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "FreeRTOS.h"
#include "task.h"
#include "pico/stdlib.h"

#include "app/usb/usb_owner.h"
#include "platform/board.h"

void vApplicationStackOverflowHook(TaskHandle_t task, char *task_name)
{
    (void)task;
    panic("FreeRTOS stack overflow in task %s", task_name);
}

int main(void)
{
    ohbp_board_init();
    ohbp_usb_owner_start();
    vTaskStartScheduler();
    panic("FreeRTOS scheduler returned");
}
