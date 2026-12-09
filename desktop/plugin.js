// Unified Hermes Desktop plugin for `hermes-plugin-call`
// Plain ESM — imports only @hermes/plugin-sdk, react, and react/jsx-runtime.

import {
  KEYBINDS_AREA,
  PALETTE_AREA,
  PANES_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  haptic,
  host
} from '@hermes/plugin-sdk'
import { useCallback, useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const DEFAULT_BASE_URL = 'http://127.0.0.1:8787'

const DEFAULT_CONTACTS = [
  { id: 'aria', name: 'Aria', subtitle: 'Personal Assistant', accent_color: '#34d399' },
  { id: 'dev', name: 'Dev', subtitle: 'Engineering & Research', accent_color: '#60a5fa' },
  { id: 'dj', name: 'Luma DJ', subtitle: 'YouTube Music · Lounge', accent_color: '#c084fc' }
]

function playBase64Wav(b64, onStart, onEnd) {
  if (!b64) return Promise.resolve()
  const binary = atob(b64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i)
  }
  const blob = new Blob([bytes], { type: 'audio/wav' })
  const url = URL.createObjectURL(blob)
  const audio = new Audio(url)
  if (onStart) onStart()
  return audio
    .play()
    .then(
      () =>
        new Promise((resolve) => {
          audio.onended = () => resolve()
          audio.onerror = () => resolve()
        })
    )
    .catch(() => {})
    .finally(() => {
      URL.revokeObjectURL(url)
      if (onEnd) onEnd()
    })
}

function useHermesCallClient(baseUrl) {
  const [connected, setConnected] = useState(false)
  const [contacts, setContacts] = useState(DEFAULT_CONTACTS)
  const [activeContact, setActiveContact] = useState(DEFAULT_CONTACTS[0])
  const [language, setLanguage] = useState('ko')
  const [caption, setCaption] = useState('Tap the mic or type below to talk.')
  const [speaking, setSpeaking] = useState(false)
  const [listening, setListening] = useState(false)
  const [tailscaleLabel, setTailscaleLabel] = useState('LAN')
  const [statusLabel, setStatusLabel] = useState('Connecting…')

  const wsRef = useRef(null)
  const recorderRef = useRef(null)
  const chunksRef = useRef([])
  const reconnectTimerRef = useRef(null)

  const connect = useCallback(() => {
    if (wsRef.current) {
      try {
        wsRef.current.close()
      } catch {
        // ignore
      }
      wsRef.current = null
    }
    const wsUrl = baseUrl.replace(/^http/i, 'ws').replace(/\/+$/, '') + '/ws/call'
    let ws
    try {
      ws = new WebSocket(wsUrl)
    } catch {
      setConnected(false)
      setStatusLabel('Offline')
      return
    }
    wsRef.current = ws

    ws.onopen = () => {
      setConnected(true)
      setStatusLabel('Connected')
    }

    ws.onmessage = (ev) => {
      let msg
      try {
        msg = JSON.parse(ev.data)
      } catch {
        return
      }
      if (msg.type === 'state' && msg.data) {
        if (Array.isArray(msg.data.contacts) && msg.data.contacts.length) {
          setContacts(msg.data.contacts)
        }
        if (msg.data.active_contact) setActiveContact(msg.data.active_contact)
        if (msg.data.language) setLanguage(msg.data.language)
        setTailscaleLabel(msg.data.tailscale?.running ? 'Tailscale' : 'LAN')
      } else if (msg.type === 'contact_changed' && msg.data?.contact) {
        setActiveContact(msg.data.contact)
        setCaption(`${msg.data.contact.name} connected.`)
      } else if (msg.type === 'language_changed' && msg.data?.language) {
        setLanguage(msg.data.language)
        setCaption(msg.data.language === 'ko' ? '음성 언어: 한국어 (KO)' : 'Voice language: English (EN)')
      } else if (msg.type === 'transcript' && msg.data?.text) {
        setCaption(`You: ${msg.data.text}`)
      } else if (msg.type === 'tool_event' && msg.data?.phase === 'pre_tool_call') {
        setCaption(msg.data.ack_text || 'Checking…')
        if (msg.data.audio_wav_b64) {
          void playBase64Wav(
            msg.data.audio_wav_b64,
            () => {
              setSpeaking(true)
              setStatusLabel('Checking…')
            },
            () => {
              setSpeaking(false)
              setStatusLabel('Connected')
            }
          )
        }
      } else if (msg.type === 'assistant_reply' && msg.data) {
        setCaption(msg.data.reply || '')
        if (msg.data.audio_wav_b64) {
          void playBase64Wav(
            msg.data.audio_wav_b64,
            () => {
              setSpeaking(true)
              setStatusLabel('Speaking')
            },
            () => {
              setSpeaking(false)
              setStatusLabel('Connected')
            }
          )
        }
      }
    }

    ws.onclose = () => {
      setConnected(false)
      setStatusLabel('Offline')
      reconnectTimerRef.current = setTimeout(connect, 3000)
    }

    ws.onerror = () => {
      setConnected(false)
      setStatusLabel('Offline')
    }
  }, [baseUrl])

  useEffect(() => {
    connect()
    return () => {
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current)
      if (wsRef.current) {
        try {
          wsRef.current.close()
        } catch {
          // ignore
        }
      }
    }
  }, [connect])

  const switchContact = useCallback(
    async (contactId) => {
      haptic('tap')
      try {
        await fetch(`${baseUrl}/api/contact`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ contact: contactId })
        })
      } catch {
        host.notify({ kind: 'warning', message: 'Hermes Call server offline. Run `hermes call start`.' })
      }
    },
    [baseUrl]
  )

  const switchLanguage = useCallback(
    async (lang) => {
      haptic('tap')
      try {
        await fetch(`${baseUrl}/api/language`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ language: lang })
        })
      } catch {
        host.notify({ kind: 'warning', message: 'Hermes Call server offline. Run `hermes call start`.' })
      }
    },
    [baseUrl]
  )

  const sendText = useCallback(
    async (text) => {
      const trimmed = String(text || '').trim()
      if (!trimmed) return
      setCaption(`You: ${trimmed}`)
      setStatusLabel('Thinking…')
      try {
        const res = await fetch(`${baseUrl}/api/chat`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: trimmed, language })
        })
        if (!res.ok) setStatusLabel('Error')
      } catch {
        setStatusLabel('Offline')
        setCaption('Run `hermes call start` to connect the voice server.')
      }
    },
    [baseUrl, language]
  )

  const resetCall = useCallback(async () => {
    haptic('tap')
    try {
      await fetch(`${baseUrl}/api/call/reset`, { method: 'POST' })
      setCaption('Started a fresh call.')
    } catch {
      // ignore
    }
  }, [baseUrl])

  const toggleMic = useCallback(async () => {
    haptic('tap')
    if (listening && recorderRef.current) {
      setListening(false)
      setStatusLabel('Connected')
      if (recorderRef.current.state !== 'inactive') recorderRef.current.stop()
      return
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      setCaption('Microphone API unavailable in this environment.')
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      chunksRef.current = []
      const rec = new MediaRecorder(stream)
      recorderRef.current = rec
      rec.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data)
      }
      rec.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop())
        const blob = new Blob(chunksRef.current, { type: rec.mimeType || 'audio/webm' })
        if (!blob.size) return
        setStatusLabel('Thinking…')
        const form = new FormData()
        form.append('audio', blob, 'desktop-call.webm')
        form.append('language', language)
        form.append('auto_reply', 'true')
        try {
          const res = await fetch(`${baseUrl}/api/stt`, { method: 'POST', body: form })
          const data = await res.json()
          if (!data.text) {
            setCaption('No speech recognized. Try speaking again or type below.')
            setStatusLabel('Connected')
          }
        } catch {
          setCaption('Could not reach Hermes Call server.')
          setStatusLabel('Offline')
        }
      }
      rec.start()
      setListening(true)
      setStatusLabel('Listening…')
    } catch {
      setCaption('Microphone permission denied.')
    }
  }, [baseUrl, language, listening])

  return {
    connected,
    contacts,
    activeContact,
    language,
    caption,
    speaking,
    listening,
    tailscaleLabel,
    statusLabel,
    connect,
    switchContact,
    switchLanguage,
    sendText,
    resetCall,
    toggleMic
  }
}

function CallSurface({ compact, baseUrl }) {
  const call = useHermesCallClient(baseUrl)
  const [draft, setDraft] = useState('')
  const accent = call.activeContact?.accent_color || '#34d399'

  const handleSubmit = (ev) => {
    ev.preventDefault()
    const val = draft
    setDraft('')
    void call.sendText(val)
  }

  return jsxs('div', {
    className: 'flex h-full flex-col justify-between overflow-hidden p-4 text-sm',
    style: {
      background: `radial-gradient(circle at 50% 24%, ${accent}24 0%, transparent 55%)`
    },
    children: [
      // Top Bar
      jsxs('div', {
        className: 'flex items-center justify-between gap-2',
        children: [
          jsxs('div', {
            className:
              'inline-flex items-center gap-2 rounded-full border border-(--ui-border-subtle) px-2.5 py-1 text-xs text-(--ui-text-secondary)',
            children: [
              jsx('span', {
                className: 'inline-block h-2 w-2 rounded-full',
                style: { backgroundColor: call.connected ? accent : '#ef4444' }
              }),
              jsx('span', { children: call.connected ? call.tailscaleLabel : 'Offline' })
            ]
          }),
          jsxs('div', {
            className: 'inline-flex rounded-full border border-(--ui-border-subtle) p-0.5 text-xs',
            children: [
              jsx('button', {
                type: 'button',
                onClick: () => void call.switchLanguage('ko'),
                className: `rounded-full px-2.5 py-0.5 font-medium ${
                  call.language === 'ko' ? 'bg-(--ui-surface-elevated) text-(--ui-text-primary)' : 'text-(--ui-text-tertiary)'
                }`,
                children: 'KO'
              }),
              jsx('button', {
                type: 'button',
                onClick: () => void call.switchLanguage('en'),
                className: `rounded-full px-2.5 py-0.5 font-medium ${
                  call.language === 'en' ? 'bg-(--ui-surface-elevated) text-(--ui-text-primary)' : 'text-(--ui-text-tertiary)'
                }`,
                children: 'EN'
              })
            ]
          })
        ]
      }),

      // Center Avatar & Contact Stage
      jsxs('div', {
        className: 'flex flex-1 flex-col items-center justify-center gap-4 text-center',
        children: [
          jsxs('div', {
            children: [
              jsx('div', {
                className: compact ? 'text-xl font-semibold' : 'text-3xl font-semibold tracking-tight',
                children: call.activeContact?.name || 'Aria'
              }),
              jsx('div', {
                className: 'text-xs text-(--ui-text-tertiary)',
                children: `${call.activeContact?.subtitle || 'Voice Call'} · ${call.statusLabel}`
              })
            ]
          }),

          jsx('div', {
            className: 'flex items-center justify-center rounded-full border-2 transition-transform',
            style: {
              width: compact ? '104px' : '156px',
              height: compact ? '104px' : '156px',
              borderColor: call.speaking || call.listening ? accent : 'rgba(255,255,255,0.18)',
              boxShadow: call.speaking || call.listening ? `0 0 36px ${accent}55` : `0 12px 32px rgba(0,0,0,0.35)`,
              background: `radial-gradient(circle at 35% 25%, ${accent}, #0f172a 85%)`,
              transform: call.speaking ? 'scale(1.04)' : 'scale(1)'
            },
            children: jsx('span', {
              className: compact ? 'text-2xl font-semibold text-white' : 'text-4xl font-semibold text-white',
              children: (call.activeContact?.name || 'A').slice(0, 1)
            })
          }),

          // Contact Switcher Pills
          jsx('div', {
            className: 'flex flex-wrap items-center justify-center gap-1.5',
            children: call.contacts.map((c) =>
              jsx(
                'button',
                {
                  type: 'button',
                  onClick: () => void call.switchContact(c.id),
                  className: `rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                    c.id === call.activeContact?.id
                      ? 'border-(--ui-border-strong) bg-(--ui-surface-elevated) text-(--ui-text-primary)'
                      : 'border-(--ui-border-subtle) text-(--ui-text-tertiary)'
                  }`,
                  children: c.name
                },
                c.id
              )
            )
          }),

          // Live Caption / Offline Hint
          jsx('div', {
            className:
              'w-full max-w-md rounded-2xl border border-(--ui-border-subtle) bg-(--ui-surface-subtle) px-3.5 py-2.5 text-xs leading-relaxed text-(--ui-text-secondary)',
            children: call.connected
              ? call.caption
              : 'Coordinator offline — run `hermes call start` in terminal, then click Reconnect.'
          })
        ]
      }),

      // Bottom Controls + Quick Message Input
      jsxs('div', {
        className: 'flex flex-col gap-2.5',
        children: [
          jsxs('form', {
            onSubmit: handleSubmit,
            className: 'flex items-center gap-2',
            children: [
              jsx('input', {
                type: 'text',
                value: draft,
                onChange: (ev) => setDraft(ev.target.value),
                placeholder: call.language === 'ko' ? '메시지 보내기…' : 'Send a message…',
                className:
                  'flex-1 rounded-full border border-(--ui-border-subtle) bg-(--ui-surface-subtle) px-3.5 py-1.5 text-xs text-(--ui-text-primary) outline-none'
              }),
              jsx('button', {
                type: 'submit',
                className: 'rounded-full px-3 py-1.5 text-xs font-semibold text-black',
                style: { backgroundColor: accent },
                children: 'Send'
              })
            ]
          }),
          jsxs('div', {
            className: 'flex items-center justify-center gap-3',
            children: [
              jsx('button', {
                type: 'button',
                onClick: () => void call.toggleMic(),
                className: 'rounded-full px-5 py-2 text-xs font-semibold text-black transition-transform',
                style: {
                  backgroundColor: call.listening ? '#ffffff' : accent
                },
                children: call.listening ? 'Stop' : 'Talk'
              }),
              !call.connected
                ? jsx('button', {
                    type: 'button',
                    onClick: () => call.connect(),
                    className:
                      'rounded-full border border-(--ui-border-subtle) px-3.5 py-2 text-xs text-(--ui-text-secondary)',
                    children: 'Reconnect'
                  })
                : jsx('button', {
                    type: 'button',
                    onClick: () => void call.resetCall(),
                    className: 'rounded-full bg-red-500/90 px-3.5 py-2 text-xs font-medium text-white',
                    children: 'End'
                  })
            ]
          })
        ]
      })
    ]
  })
}

export default {
  id: 'call',
  name: 'Hermes Call',
  register(ctx) {
    const baseUrl = String(ctx.storage?.get?.('coordinatorUrl') || DEFAULT_BASE_URL)

    const postQuick = async (path, payload, label) => {
      try {
        await fetch(`${baseUrl}${path}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        })
        host.notify({ kind: 'info', message: label })
      } catch {
        host.notify({ kind: 'warning', message: 'Hermes Call server offline. Run `hermes call start`.' })
      }
    }

    ctx.registerMany([
      // 1. Full Call Page Route
      {
        id: 'page',
        area: ROUTES_AREA,
        data: { path: '/call' },
        render: () => jsx(CallSurface, { compact: false, baseUrl })
      },
      // 2. Sidebar Navigation Item
      {
        id: 'nav',
        area: SIDEBAR_NAV_AREA,
        order: 65,
        data: { path: '/call', label: 'Call', codicon: 'mic' }
      },
      // 3. Dockable Side Call Pane beside Chat
      {
        id: 'pane',
        area: PANES_AREA,
        title: 'Call',
        data: { placement: 'right', width: '290px', collapsible: true },
        render: () => jsx(CallSurface, { compact: true, baseUrl })
      },
      // 4. Command Palette Entries
      {
        id: 'palette-open',
        area: PALETTE_AREA,
        data: {
          id: 'call.open',
          label: 'Hermes Call: Open Voice Call',
          keywords: ['call', 'voice', 'avatar', 'phone'],
          run: () => host.navigate('/call')
        }
      },
      {
        id: 'palette-aria',
        area: PALETTE_AREA,
        data: {
          id: 'call.contact.aria',
          label: 'Hermes Call: Switch to Aria',
          keywords: ['call', 'aria', 'assistant'],
          run: () => void postQuick('/api/contact', { contact: 'aria' }, 'Switched call to Aria')
        }
      },
      {
        id: 'palette-dev',
        area: PALETTE_AREA,
        data: {
          id: 'call.contact.dev',
          label: 'Hermes Call: Switch to Dev',
          keywords: ['call', 'dev', 'coding'],
          run: () => void postQuick('/api/contact', { contact: 'dev' }, 'Switched call to Dev')
        }
      },
      {
        id: 'palette-dj',
        area: PALETTE_AREA,
        data: {
          id: 'call.contact.dj',
          label: 'Hermes Call: Switch to Luma DJ',
          keywords: ['call', 'dj', 'music', 'youtube'],
          run: () => void postQuick('/api/contact', { contact: 'dj' }, 'Switched call to Luma DJ')
        }
      },
      // 5. Keybind (Cmd+Shift+V -> Open Voice Call)
      {
        id: 'keybind-open',
        area: KEYBINDS_AREA,
        data: {
          id: 'call.open',
          label: 'Open Hermes Call',
          category: 'Hermes Call',
          defaults: ['mod+shift+v'],
          run: () => host.navigate('/call')
        }
      }
    ])
  }
}
