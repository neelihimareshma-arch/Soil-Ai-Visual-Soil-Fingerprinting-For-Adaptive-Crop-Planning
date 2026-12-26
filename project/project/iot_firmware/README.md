# ESP32 ThingSpeak Sensor Firmware & Wiring Guide

Use [`esp32_thingspeak.ino`](./esp32_thingspeak.ino) to stream live soil & microclimate readings from an **ESP32** node directly to your ThingSpeak channel every **20 seconds** (respecting ThingSpeak's 15-second free-tier update limit).

## ThingSpeak Field Mapping

| ThingSpeak Field | Sensor Metric | Unit | Pin / Interface |
|---|---|---|---|
| `field1` | Soil Moisture | `%` | Analog GPIO 34 (`ADC1`) |
| `field2` | Air Temperature | `°C` | Digital GPIO 4 (DHT22) |
| `field3` | Relative Humidity | `%` | Digital GPIO 4 (DHT22) |
| `field4` | Soil pH | `0–14` | Analog GPIO 35 (`ADC1`) |
| `field5` | Nitrogen (N) *(optional)* | `kg/ha` | UART2 RS485 (`RX=16, TX=17`) |
| `field6` | Phosphorus (P) *(optional)* | `kg/ha` | UART2 RS485 (`RX=16, TX=17`) |
| `field7` | Potassium (K) *(optional)* | `kg/ha` | UART2 RS485 (`RX=16, TX=17`) |

*(If `field8` is configured for a rain gauge, map it to Rainfall in **Admin -> Sensors**.)*

## Wiring Table

| Module | Module Pin | ESP32 Pin | Notes |
|---|---|---|---|
| Capacitive Soil Moisture v1.2 | `VCC` / `GND` / `AOUT` | `3.3V` / `GND` / `GPIO 34` | ADC1 only (`GPIO 34–39`) works reliably alongside Wi-Fi |
| DHT22 Sensor | `VCC` / `GND` / `DATA` | `3.3V` / `GND` / `GPIO 4` | Add a 10 kΩ pull-up resistor between `VCC` and `DATA` |
| Analog Soil pH Probe | `VCC` / `GND` / `PO` | `3.3V` (or `5V` w/ divider) / `GND` / `GPIO 35` | Keep probe voltage `<= 3.3V` on ESP32 ADC pin |
| MAX485 RS485 Transceiver *(optional)* | `RO` / `DI` / `DE+RE` | `GPIO 16` / `GPIO 17` / `GPIO 18` | Connect `A`/`B` to the Modbus NPK soil sensor |

> **Calibration Notice:** `MOISTURE_RAW_DRY`, `MOISTURE_RAW_WET`, `PH_VOLTAGE_AT_7`, and `PH_SLOPE` **must be calibrated individually per probe** before field deployment.
