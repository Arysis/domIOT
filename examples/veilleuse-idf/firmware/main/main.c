/* Night light in plain ESP-IDF: the PIR on GPIO3 turns the LED on GPIO10 on,
 * dimmed to 30 % by the LEDC, for 20 seconds after the last motion. */
#include <stdio.h>

#include "driver/gpio.h"
#include "driver/ledc.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define PIR_GPIO GPIO_NUM_3
#define LED_GPIO GPIO_NUM_10
#define ON_FOR_US (20 * 1000 * 1000LL)
#define DUTY_30 (8191 * 30 / 100) /* 13-bit duty */

static void led(uint32_t duty)
{
    ledc_set_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0, duty);
    ledc_update_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0);
}

void app_main(void)
{
    gpio_config_t pir = {
        .pin_bit_mask = 1ULL << PIR_GPIO,
        .mode = GPIO_MODE_INPUT,
        .pull_down_en = GPIO_PULLDOWN_ENABLE,
    };
    gpio_config(&pir);

    ledc_timer_config_t timer = {
        .speed_mode = LEDC_LOW_SPEED_MODE,
        .duty_resolution = LEDC_TIMER_13_BIT,
        .timer_num = LEDC_TIMER_0,
        .freq_hz = 5000,
        .clk_cfg = LEDC_AUTO_CLK,
    };
    ledc_timer_config(&timer);
    ledc_channel_config_t channel = {
        .gpio_num = LED_GPIO,
        .speed_mode = LEDC_LOW_SPEED_MODE,
        .channel = LEDC_CHANNEL_0,
        .timer_sel = LEDC_TIMER_0,
        .duty = 0,
    };
    ledc_channel_config(&channel);
    printf("veilleuse: ready\n");

    int64_t off_at = 0;
    bool on = false;
    for (;;) {
        int64_t now = esp_timer_get_time();
        if (gpio_get_level(PIR_GPIO)) {
            off_at = now + ON_FOR_US;
            if (!on) {
                led(DUTY_30);
                on = true;
                printf("veilleuse: motion, LED on\n");
            }
        } else if (on && now >= off_at) {
            led(0);
            on = false;
            printf("veilleuse: LED off\n");
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}
