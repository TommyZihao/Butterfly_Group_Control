/* BF-GW/1: AI BOX1 (ESP32-S3), bidirectional PC <-> ESP-NOW bridge.
 * New independent sketch. Does not replace or flash the old BU01 gateway.
 * USB/UART0 and J3 UART1 both use 921600 8N1. J3 TX=IO18 RX=IO8.
 * This matches the inspected AI BOX1's existing swapped UART wiring.
 * Serial envelope: TX <id> <destination MAC> <hex bytes>\n
 *                 RX <source MAC> <rssi> <hex bytes>\n
 * A queued ACK is NOT a radio delivery acknowledgement. DONE is MAC-level only.
 */
#include <Arduino.h>
#include <WiFi.h>
#include <esp_now.h>
#include <esp_wifi.h>
#include <esp_mac.h>
#include <esp_idf_version.h>

static constexpr uint32_t BAUD = 921600;
static constexpr uint8_t CHANNEL = 1;
static constexpr int UART_TX = 18, UART_RX = 8;
static constexpr uint32_t TX_MAX_AGE_MS = 180, PC_TIMEOUT_MS = 1000;
struct RxPacket { uint8_t mac[6]; int8_t rssi; uint16_t len; uint8_t data[250]; };
struct TxPacket { uint32_t id, received; uint8_t mac[6]; uint16_t len; uint8_t data[250]; };
struct InputLine { char data[600]; size_t used = 0; bool discard = false; };
static QueueHandle_t rxQueue, txQueue;
static InputLine usbInput, uartInput;
static uint8_t localMac[6];
static uint32_t lastPcMs = 0, dropped = 0, receivedCount = 0, pcTimeouts = 0, lastYieldMs = 0;
static bool pcAlive = false, txBusy = false, radioReady = false;
static TxPacket inFlight;
static volatile bool sentReady = false;
static volatile esp_now_send_status_t sentStatus;

void output(const char* line) { Serial.println(line); Serial1.println(line); }
void macText(const uint8_t* mac, char* out) {
  snprintf(out, 18, "%02X:%02X:%02X:%02X:%02X:%02X", mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
}
void hello() {
  if(!radioReady) {output("ERR 0 RADIO_NOT_READY"); return;}
  char mac[18], line[80]; macText(localMac, mac);
  snprintf(line, sizeof(line), "GW BF-GW/1 %s %u", mac, CHANNEL); output(line);
}
int nibble(char c) {
  if (c >= '0' && c <= '9') return c-'0';
  if (c >= 'a' && c <= 'f') return c-'a'+10;
  if (c >= 'A' && c <= 'F') return c-'A'+10;
  return -1;
}
bool parseMac(const char* text, uint8_t* mac) {
  if (strlen(text) != 17) return false;
  for (int i=0; i<6; ++i) {
    int hi=nibble(text[i*3]), lo=nibble(text[i*3+1]);
    if (hi<0 || lo<0 || (i<5 && text[i*3+2]!=':')) return false;
    mac[i]=(hi<<4)|lo;
  }
  return true;
}
void reply(const char* kind, uint32_t id, const char* result) {
  char line[96]; snprintf(line,sizeof(line),"%s %lu %s",kind,(unsigned long)id,result); output(line);
}
void onReceive(const esp_now_recv_info_t* info, const uint8_t* data, int len) {
  if (!info || !data || len<1 || len>250) return;
  RxPacket packet{};
  memcpy(packet.mac,info->src_addr,6);
  packet.rssi=info->rx_ctrl ? info->rx_ctrl->rssi : 0;
  packet.len=len; memcpy(packet.data,data,len);
  if (xQueueSend(rxQueue,&packet,0)!=pdTRUE) ++dropped;
}
#if ESP_IDF_VERSION >= ESP_IDF_VERSION_VAL(5, 5, 0)
void onSent(const esp_now_send_info_t*, esp_now_send_status_t status) {
#else
void onSent(const uint8_t*, esp_now_send_status_t status) {
#endif
  sentStatus=status; sentReady=true;
}
bool ensurePeer(const uint8_t* mac) {
  if (esp_now_is_peer_exist(mac)) return true;
  esp_now_peer_info_t peer{};
  memcpy(peer.peer_addr,mac,6); peer.channel=CHANNEL; peer.ifidx=WIFI_IF_STA; peer.encrypt=false;
  if (esp_now_add_peer(&peer)!=ESP_OK) return false;
  // Butterfly remote frames use standard 11b, while incoming BU01 LR frames are accepted.
  esp_now_rate_config_t rate{};
  rate.phymode=WIFI_PHY_MODE_11B; rate.rate=WIFI_PHY_RATE_1M_L;
  if (esp_now_set_peer_rate_config(mac,&rate)!=ESP_OK) {
    esp_now_del_peer(mac); return false;
  }
  return true;
}
void command(char* line) {
  if (!strcmp(line,"HELLO")) { hello(); return; }
  if (!strcmp(line,"PING")) { lastPcMs=millis(); pcAlive=true; return; }
  if (!strcmp(line,"STATUS")) {
    char result[140];
    snprintf(result,sizeof(result),"STAT RX=%lu DROP=%lu PC_TIMEOUT=%lu QUEUED=%u TX=IO%d RX=IO%d",
             (unsigned long)receivedCount,(unsigned long)dropped,(unsigned long)pcTimeouts,
             (unsigned)uxQueueMessagesWaiting(txQueue),UART_TX,UART_RX);
    output(result); return;
  }
  char* save=nullptr;
  char* verb=strtok_r(line," ",&save);
  char* idText=strtok_r(nullptr," ",&save);
  char* mac=strtok_r(nullptr," ",&save);
  char* hex=strtok_r(nullptr," ",&save);
  char* extra=strtok_r(nullptr," ",&save);
  if (!verb || strcmp(verb,"TX") || !idText || !mac || !hex || extra) {
    reply("ERR",0,"FORMAT"); return;
  }
  char* end=nullptr;
  unsigned long long parsed=strtoull(idText,&end,10);
  if (!*idText || *idText=='-' || *end || parsed>UINT32_MAX) { reply("ERR",0,"ID"); return; }
  TxPacket packet{}; packet.id=(uint32_t)parsed; packet.received=millis();
  size_t chars=strlen(hex);
  if (!parseMac(mac,packet.mac) || chars<2 || chars>500 || chars%2) {
    reply("ERR",packet.id,"MAC_OR_LENGTH"); return;
  }
  bool broadcast=true;
  for(int i=0;i<6;i++) if(packet.mac[i]!=0xFF) broadcast=false;
  if ((packet.mac[0]&1) && !broadcast) { reply("ERR",packet.id,"MULTICAST"); return; }
  packet.len=chars/2;
  for(size_t i=0;i<packet.len;i++) {
    int hi=nibble(hex[i*2]),lo=nibble(hex[i*2+1]);
    if(hi<0 || lo<0) { reply("ERR",packet.id,"HEX"); return; }
    packet.data[i]=(hi<<4)|lo;
  }
  if (!pcAlive || millis()-lastPcMs>PC_TIMEOUT_MS) { reply("ERR",packet.id,"PING_REQUIRED"); return; }
  if(xQueueSend(txQueue,&packet,0)!=pdTRUE) { reply("ERR",packet.id,"QUEUE_FULL"); return; }
  reply("ACK",packet.id,"QUEUED");
}
void poll(Stream& port, InputLine& input) {
  // Bound work per loop so a noisy serial sender cannot starve receive/forward tasks.
  for(int i=0;i<1024 && port.available();++i) {
    int c=port.read();
    if(c=='\n') {
      if(input.discard) reply("ERR",0,"LINE_TOO_LONG");
      else if(input.used) { input.data[input.used]=0; command(input.data); }
      input.used=0; input.discard=false;
    } else if(c!='\r' && !input.discard) {
      if(c<32 || c>126 || input.used>=sizeof(input.data)-1) {input.discard=true; input.used=0;}
      else input.data[input.used++]=char(c);
    }
  }
}
void setup() {
  Serial.setTxBufferSize(4096); Serial.setRxBufferSize(4096);
  Serial.begin(BAUD);
  Serial1.setTxBufferSize(4096); Serial1.setRxBufferSize(4096);
  Serial1.begin(BAUD,SERIAL_8N1,UART_RX,UART_TX);
  rxQueue=xQueueCreate(128,sizeof(RxPacket)); txQueue=xQueueCreate(48,sizeof(TxPacket));
  if(!rxQueue || !txQueue) {output("ERR 0 QUEUE_INIT"); return;}
  WiFi.persistent(false);
  if(!WiFi.mode(WIFI_STA)) {output("ERR 0 WIFI_START"); return;}
  WiFi.disconnect(false,true);
  if(esp_wifi_set_protocol(WIFI_IF_STA,WIFI_PROTOCOL_11B|WIFI_PROTOCOL_11G|WIFI_PROTOCOL_11N|WIFI_PROTOCOL_LR)!=ESP_OK ||
     esp_wifi_set_ps(WIFI_PS_NONE)!=ESP_OK || esp_wifi_set_channel(CHANNEL,WIFI_SECOND_CHAN_NONE)!=ESP_OK ||
     esp_wifi_set_max_tx_power(78)!=ESP_OK || esp_now_init()!=ESP_OK ||
     esp_now_register_recv_cb(onReceive)!=ESP_OK || esp_now_register_send_cb(onSent)!=ESP_OK) {
    output("ERR 0 RADIO_INIT"); return;
  }
  esp_read_mac(localMac,ESP_MAC_WIFI_STA);
  radioReady=true;
  hello();
}
void loop() {
  if(!rxQueue || !txQueue) {delay(10); return;}
  poll(Serial,usbInput); poll(Serial1,uartInput);
  if(pcAlive && millis()-lastPcMs>PC_TIMEOUT_MS) {
    pcAlive=false; xQueueReset(txQueue); ++pcTimeouts;
    // Do not repeat a stale armed/stick state after the host stops.
    // Butterfly-side input failsafe remains responsible for full link loss.
    output("ERR 0 PC_TIMEOUT");
  }
  if(sentReady) {
    esp_now_send_status_t result=sentStatus; sentReady=false;
    if(txBusy) reply("DONE",inFlight.id,result==ESP_NOW_SEND_SUCCESS ? "OK" : "FAIL");
    txBusy=false;
  }
  if(radioReady && pcAlive && !txBusy && xQueueReceive(txQueue,&inFlight,0)==pdTRUE) {
    if(millis()-inFlight.received>TX_MAX_AGE_MS) reply("ERR",inFlight.id,"STALE");
    else if(!ensurePeer(inFlight.mac)) reply("ERR",inFlight.id,"PEER");
    else {
      txBusy=true;
      esp_err_t err=esp_now_send(inFlight.mac,inFlight.data,inFlight.len);
      if(err!=ESP_OK) {txBusy=false; reply("ERR",inFlight.id,"RADIO_SEND");}
    }
  }
  RxPacket packet;
  for(int n=0;n<16 && xQueueReceive(rxQueue,&packet,0)==pdTRUE;n++) {
    char mac[18],line[560]; macText(packet.mac,mac);
    int offset=snprintf(line,sizeof(line),"RX %s %d ",mac,int(packet.rssi));
    for(int i=0;i<packet.len;i++) {snprintf(line+offset,3,"%02x",packet.data[i]); offset+=2;}
    line[offset]=0; output(line); ++receivedCount;
  }
  const bool rxIdle = uxQueueMessagesWaiting(rxQueue) == 0;
  const bool txIdle = !sentReady && (txBusy || !pcAlive || uxQueueMessagesWaiting(txQueue) == 0);
  const uint32_t nowMs = millis();
  if ((rxIdle && txIdle) || (uint32_t)(nowMs - lastYieldMs) >= 100) {
    lastYieldMs = nowMs;
    delay(1);
  }
}
