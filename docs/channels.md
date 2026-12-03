# Channels

**English** · [简体中文](channels.zh-CN.md)

A channel is **the binding to one messaging platform** — where you talk to
my-jarvis from. The counterpart of a [connector](connectors.md): connectors
bring data *from external systems* (MCP, machine-to-machine); channels bring
*you* (a chat app, human-to-machine). A bound channel becomes an
[entrance](concepts.md) in the message protocol.

| | Answers | Form |
|---|---|---|
| **Connector** | Which external system does data come from? | MCP server |
| **Channel** | Where do you talk to jarvis from? | IM platform binding |

## The first channel: WeCom AI bot (long connection)

The only chat platform with an official, personal-use-friendly bot API in the
WeChat family is the **WeCom 智能机器人** in **API mode with a long
connection** (WebSocket to `wss://openws.work.weixin.qq.com`). The binding
takes just a **Bot ID + Secret** — no public URL, no signature verification,
no AES decryption. my-jarvis holds the outbound connection, so a purely local
deployment works with **zero tunneling**.

Personal-WeChat unofficial protocol libraries (wechaty, itchat, …) are
deliberately not supported: no official API, real ban risk, wrong default for
an open-source product.

## Binding flow

Console → **通道** (after connectors):

1. WeCom client → 工作台 → 智能机器人 → create a bot (manual) → choose
   **API mode**, connection type **长连接** (long connection).
2. The page generates a **Bot ID** and **Secret** — enter them in the drawer.
3. Fill the **allowed senders** (WeCom address-book accounts), enable, press
   **test** — the test really opens the WebSocket and subscribes, validating
   both credentials.
4. Talk to the bot: single chat or @ it in a group. Reconnecting is automatic
   (a new connection supersedes the old one — gateway restarts self-heal).

## Storage and safety

- **Credentials live in the system keychain** (service `my-jarvis`, keys
  `wecom/bot_id` / `wecom/bot_secret`). The API is write-only; listings report
  `has_value` only (even the bot id is masked in status).
- The binding itself (enabled, allowed senders, default chat) is
  `~/.my-jarvis/channels/wecom.yaml`. The old `wecom:` section in
  `jarvis.yaml` is deprecated (kept, ignored), as is the pre-bot
  self-built-app callback mode (corp id / token / AES key credentials).
- **The sender whitelist is a gate, not a routing**: an empty list admits
  nobody — enable the channel only after filling it. Out-of-list senders are
  silently ignored (but recorded, see next).
- **Message viewer**: each channel card's 会话 drawer lists the last 100
  inbound messages (time, sender id, text, accepted/rejected) — including
  rejected ones. One click on 加白 adds the sender to the whitelist; no more
  digging through logs for userids.
- Replies ride the long connection: within WeCom's ~3-minute window they go as
  `aibot_respond_msg` (threaded under your message); later replies, progress
  and scheduled pushes go as `aibot_send_msg` markdown to your last chat, or
  to the binding's default chat id. (Long agent tasks exceed the 3-minute
  window — the reply arrives as a push instead.)

## Second channel: WhatsApp (Baileys bridge)

**Unofficial protocol, chosen deliberately** (with informed consent): Meta's
official Cloud API has no long-connection mode — webhook only, requiring a
public URL — which conflicts with local-first. The WhatsApp channel therefore
bridges **Baileys** over a Node subprocess:

- Enable in the console; the first start auto-installs dependencies
  (`npm install`, ~30–60 s), then shows a **QR code** rendered in the binding
  drawer — scan with WhatsApp, the session persists on disk and survives
  restarts (rescan = 删除会话重新扫码).
- The whitelist takes **phone numbers with country code** (e.g.
  8613800138000); group messages are matched by the sender's participant
  number. Replies go back to the chat they came from.
- ⚠ Violates WhatsApp ToS with real ban risk — use a dedicated number.

## Second channel: WhatsApp (Baileys bridge)

**Unofficial protocol, chosen deliberately** (with informed consent): Meta's
official Cloud API has no long-connection mode — webhook only, requiring a
public URL — which conflicts with local-first. The WhatsApp channel therefore
bridges **Baileys** over a Node subprocess:

- Enable in the console; the first start auto-installs dependencies
  (`npm install`, ~30–60 s), then shows a **QR code** rendered in the binding
  drawer — scan with WhatsApp, the session persists on disk and survives
  restarts (rescan = 删除会话重新扫码).
- The whitelist takes **phone numbers with country code** (e.g.
  8613800138000); group messages are matched by the sender's participant
  number. Replies go back to the chat they came from.
- ⚠ Violates WhatsApp ToS with real ban risk — use a dedicated number.

## Adding future channels

The channel registry (`my_jarvis/channels/registry.py`) lists types; ones
marked `planned` (WeChat official account, Telegram) show grayed in the
console. Adding a channel = one registry entry + one
`entrances/<type>.py` driver + one `Entrance` enum value — two reference
implementations exist: the wecom long-connection client and the whatsapp
subprocess bridge (`my_jarvis/entrances/whatsapp.py` +
`my_jarvis/whatsapp/bridge.js`).

The wecom driver got a **liveness watchdog** (75 s without any inbound frame ⇒
reconnect — WeCom kicks connections silently) and the channel test no longer
opens a second connection while the main one is live (a new subscribe kicks
the old one — the test button used to kill the channel). Rejected senders are
logged (with the userid, so you can copy it into the whitelist), and every
unknown frame is logged too.
