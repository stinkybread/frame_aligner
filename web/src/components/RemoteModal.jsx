import React, { useEffect, useState } from "react";
import { RefreshCw, Send, Smartphone, Unlink, X } from "lucide-react";
import { apiJson } from "../api";

/** PC-only settings for watching from a phone on the same Wi-Fi, plus Discord and Telegram alerts. */
export default function RemoteModal({ onClose, notify }) {
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = () => apiJson("/api/remote/settings").then(setData).catch((e) => notify(e.message, { error: true }));
  useEffect(() => {
    load();
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const save = async (patch, msg = "") => {
    setBusy(true);
    try {
      const next = await apiJson("/api/remote/settings", { method: "POST", body: JSON.stringify(patch) });
      setData(next);
      if (msg) notify(msg);
    } catch (e) {
      notify(e.message, { error: true });
    } finally {
      setBusy(false);
    }
  };

  const rotateCode = async () => {
    try {
      const pairing = await apiJson("/api/remote/code", { method: "POST" });
      setData((prev) => ({ ...prev, pairing }));
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const revokeAll = async () => {
    try {
      await apiJson("/api/remote/revoke", { method: "POST" });
      load();
      notify("All paired devices were disconnected.");
    } catch (e) {
      notify(e.message, { error: true });
    }
  };

  const testDiscord = async () => {
    setBusy(true);
    try {
      await save({ discord_webhook: data.discord_webhook, discord_enabled: data.discord_enabled });
      await apiJson("/api/remote/test-discord", { method: "POST", body: JSON.stringify({ discord_webhook: data.discord_webhook }) });
      notify("Test message sent to Discord.");
    } catch (e) {
      notify(e.message, { error: true });
    } finally {
      setBusy(false);
    }
  };

  const detectTelegram = async () => {
    setBusy(true);
    try {
      const d = await apiJson("/api/remote/telegram-detect", { method: "POST", body: JSON.stringify({ token: data.telegram_token }) });
      setData((prev) => ({ ...prev, telegram_chat_id: d.chat_id }));
      notify(`Found Telegram chat (${d.who}).`);
    } catch (e) {
      notify(e.message, { error: true });
    } finally {
      setBusy(false);
    }
  };

  const testTelegram = async () => {
    setBusy(true);
    try {
      await save({ telegram_token: data.telegram_token, telegram_chat_id: data.telegram_chat_id, telegram_enabled: data.telegram_enabled });
      await apiJson("/api/remote/test-telegram", {
        method: "POST",
        body: JSON.stringify({ telegram_token: data.telegram_token, telegram_chat_id: data.telegram_chat_id }),
      });
      notify("Test message sent to Telegram.");
    } catch (e) {
      notify(e.message, { error: true });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal remote-modal" role="dialog" aria-modal="true" aria-label="Phone watch and alerts" tabIndex={-1}>
        <div className="row between">
          <div className="row" style={{ gap: 10 }}>
            <Smartphone size={20} />
            <h2 className="title">Phone watch &amp; alerts</h2>
          </div>
          <button className="btn icon sm" onClick={onClose} aria-label="Close"><X size={17} /></button>
        </div>

        {!data ? (
          <p className="dim">Loading…</p>
        ) : (
          <div className="stack" style={{ gap: 18 }}>
            <section className="remote-section">
              <label className="toggle">
                <span>
                  <strong>Let other devices watch</strong>
                  <small>Opens a slim watch &amp; pause page on your Wi-Fi. Takes effect next time FrameAligner starts. Files and settings stay PC-only.</small>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  className="switch"
                  checked={data.allow_remote}
                  disabled={busy}
                  onChange={(e) => save({ allow_remote: e.target.checked }, e.target.checked ? "Restart FrameAligner so your phone can reach it." : "Remote watch switched off for the next start.")}
                />
              </label>

              {data.allow_remote && !data.network_listening && (
                <div className="notice soft small" style={{ marginTop: 10 }}>
                  Close and restart FrameAligner to listen on your Wi-Fi. If Windows Firewall asks, allow private networks.
                </div>
              )}

              {(data.allow_remote || data.network_listening) && (
                <div className="qr-box">
                  <div className="qr-svg" dangerouslySetInnerHTML={{ __html: data.qr_svg }} />
                  <div className="stack grow" style={{ gap: 8 }}>
                    <div className="small dim">Scan with your phone or open:</div>
                    <div className="path num" style={{ fontWeight: 600, color: "var(--ink)" }}>{data.phone_url}</div>
                    <div className="row wrap" style={{ gap: 10, marginTop: 4 }}>
                      <span className="dim small">Pairing code:</span>
                      <strong className="num pair-code">{data.pairing?.code}</strong>
                      <button className="btn sm" onClick={rotateCode} title="New 6-digit code"><RefreshCw size={13} /> New code</button>
                    </div>
                    {data.paired_devices?.length > 0 && (
                      <div className="row between wrap" style={{ marginTop: 4 }}>
                        <span className="small dim">{data.paired_devices.length} paired device{data.paired_devices.length === 1 ? "" : "s"}</span>
                        <button className="btn sm bare" onClick={revokeAll}><Unlink size={13} /> Disconnect all</button>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </section>

            <section className="remote-section stack" style={{ gap: 10 }}>
              <label className="toggle">
                <span>
                  <strong>Discord</strong>
                  <small>Posts the run summary picture and counts when a job ends or fails.</small>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  className="switch"
                  checked={data.discord_enabled}
                  onChange={(e) => save({ discord_enabled: e.target.checked })}
                />
              </label>
              <div className="row">
                <input
                  className="input sm grow"
                  placeholder="https://discord.com/api/webhooks/..."
                  value={data.discord_webhook}
                  onChange={(e) => setData((p) => ({ ...p, discord_webhook: e.target.value }))}
                  onBlur={() => save({ discord_webhook: data.discord_webhook })}
                />
                <button className="btn sm" disabled={busy || !data.discord_webhook.trim()} onClick={testDiscord}>
                  <Send size={13} /> Test
                </button>
              </div>
            </section>

            <section className="remote-section stack" style={{ gap: 10 }}>
              <label className="toggle">
                <span>
                  <strong>Telegram</strong>
                  <small>Make a bot with @BotFather, paste its token, send it "hi", then click Find chat.</small>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  className="switch"
                  checked={data.telegram_enabled}
                  onChange={(e) => save({ telegram_enabled: e.target.checked })}
                />
              </label>
              <div className="row">
                <input
                  className="input sm grow"
                  placeholder="Bot token from @BotFather"
                  value={data.telegram_token}
                  onChange={(e) => setData((p) => ({ ...p, telegram_token: e.target.value }))}
                  onBlur={() => save({ telegram_token: data.telegram_token })}
                />
                <button className="btn sm" disabled={busy || !data.telegram_token.trim()} onClick={detectTelegram}>Find chat</button>
              </div>
              <div className="row">
                <input
                  className="input sm grow"
                  placeholder="Chat ID (filled by Find chat)"
                  value={data.telegram_chat_id}
                  onChange={(e) => setData((p) => ({ ...p, telegram_chat_id: e.target.value }))}
                  onBlur={() => save({ telegram_chat_id: data.telegram_chat_id })}
                />
                <button className="btn sm" disabled={busy || !data.telegram_token.trim() || !data.telegram_chat_id.trim()} onClick={testTelegram}>
                  <Send size={13} /> Test
                </button>
              </div>
              <span className="dim small">Tokens and links are kept private on this PC, never in project folders.</span>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
