// Unified Hermes Desktop plugin for `hermes-plugin-call`
// Full-duplex hands-free VAD + barge-in + streaming audio + 60fps lip-sync avatar.
// Plain ESM — imports only @hermes/plugin-sdk, react, and react/jsx-runtime.

import {
  KEYBINDS_AREA,
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  haptic,
  host
} from '@hermes/plugin-sdk'
import { useCallback, useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const DEFAULT_BASE_URL = 'http://127.0.0.1:8788'
const TARGET_SR = 16000
let _activeAudioOwner = 0
let _nextAudioOwnerId = 1

const DEFAULT_CONTACTS = [
  { id: 'aria', name: 'Aria', subtitle: 'Personal Assistant', accent_color: '#34d399' },
  { id: 'dev', name: 'Dev', subtitle: 'Engineering & Research', accent_color: '#60a5fa' }
]

function downsampleTo16k(input, inputRate) {
  if (inputRate === TARGET_SR) {
    const out = new Int16Array(input.length)
    for (let i = 0; i < input.length; i += 1) {
      const s = Math.max(-1, Math.min(1, input[i]))
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff
    }
    return out
  }
  const ratio = inputRate / TARGET_SR
  const newLen = Math.max(1, Math.floor(input.length / ratio))
  const out = new Int16Array(newLen)
  for (let i = 0; i < newLen; i += 1) {
    const start = Math.floor(i * ratio)
    const end = Math.min(input.length, Math.floor((i + 1) * ratio))
    let sum = 0
    let count = 0
    for (let j = start; j < end; j += 1) {
      sum += input[j]
      count += 1
    }
    const sample = count > 0 ? sum / count : 0
    const clamped = Math.max(-1, Math.min(1, sample))
    out[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff
  }
  return out
}

function encodeWav16k(pcm16) {
  const buffer = new ArrayBuffer(44 + pcm16.length * 2)
  const view = new DataView(buffer)
  const writeStr = (offset, str) => {
    for (let i = 0; i < str.length; i += 1) view.setUint8(offset + i, str.charCodeAt(i))
  }
  writeStr(0, 'RIFF')
  view.setUint32(4, 36 + pcm16.length * 2, true)
  writeStr(8, 'WAVE')
  writeStr(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, TARGET_SR, true)
  view.setUint32(28, TARGET_SR * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  writeStr(36, 'data')
  view.setUint32(40, pcm16.length * 2, true)
  let pos = 44
  for (let i = 0; i < pcm16.length; i += 1) {
    view.setInt16(pos, pcm16[i], true)
    pos += 2
  }
  return new Blob([buffer], { type: 'audio/wav' })
}

function drawAvatarFrame(ctx, w, h, now, state) {
  const cx = w / 2
  const cy = h / 2
  const t = now / 1000
  const isDev = state.contactId === 'dev'
  const accent = state.accent || '#34d399'
  const outLevel = state.mood === 'speaking' ? state.outLevel : 0
  const inLevel = state.mood === 'listening' ? state.inLevel : 0

  if (now >= state.nextBlinkAt) {
    state.blinkProgress += 0.22
    if (state.blinkProgress >= Math.PI) {
      state.blinkProgress = 0
      state.nextBlinkAt = now + 2400 + Math.random() * 3400
    }
  }
  const blink = Math.sin(state.blinkProgress)

  const targetMouth = Math.min(1, outLevel * 2.6)
  state.mouthOpen += (targetMouth - state.mouthOpen) * 0.35

  ctx.clearRect(0, 0, w, h)
  const bg = ctx.createRadialGradient(cx, cy * 0.85, 18, cx, cy, w * 0.65)
  if (isDev) {
    bg.addColorStop(0, '#1e3a5f')
    bg.addColorStop(0.6, '#0f172a')
    bg.addColorStop(1, '#060911')
  } else {
    bg.addColorStop(0, '#124e44')
    bg.addColorStop(0.6, '#0c1f24')
    bg.addColorStop(1, '#060b0f')
  }
  ctx.fillStyle = bg
  ctx.fillRect(0, 0, w, h)

  const auraR = w * 0.3 + outLevel * 22 + inLevel * 16 + Math.sin(t * 2.2) * 3
  const aura = ctx.createRadialGradient(cx, cy, w * 0.12, cx, cy, auraR)
  aura.addColorStop(0, `${accent}44`)
  aura.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = aura
  ctx.beginPath()
  ctx.arc(cx, cy, auraR, 0, Math.PI * 2)
  ctx.fill()

  const scale = w / 320
  const breatheY = Math.sin(t * 1.9) * 3.2
  const swayX = Math.sin(t * 0.9) * 2.2
  const tilt =
    state.mood === 'listening'
      ? 0.045 + inLevel * 0.03
      : state.mood === 'thinking'
        ? -0.04
        : Math.sin(t * 0.7) * 0.018

  ctx.save()
  ctx.translate(cx + swayX * scale, cy + (16 + breatheY) * scale)
  ctx.scale(scale, scale)
  ctx.rotate(tilt)

  // Shoulders
  ctx.fillStyle = isDev ? '#1e293b' : '#15292d'
  ctx.beginPath()
  ctx.ellipse(0, 118, 86, 54, 0, Math.PI, Math.PI * 2)
  ctx.fill()

  // Back hair
  ctx.fillStyle = isDev ? '#172033' : '#18242b'
  if (!isDev) {
    ctx.beginPath()
    ctx.ellipse(0, 12, 74, 88, 0, 0, Math.PI * 2)
    ctx.fill()
  }

  // Neck
  ctx.fillStyle = isDev ? '#e5bfa6' : '#f1cbb5'
  ctx.fillRect(-16, 48, 32, 34)

  // Face
  const skin = ctx.createLinearGradient(0, -68, 0, 62)
  skin.addColorStop(0, isDev ? '#f3d1ba' : '#fae0ce')
  skin.addColorStop(1, isDev ? '#e0b599' : '#ecc1a8')
  ctx.fillStyle = skin
  ctx.beginPath()
  ctx.ellipse(0, -4, 56, 65, 0, 0, Math.PI * 2)
  ctx.fill()

  // Cheeks
  ctx.fillStyle = isDev ? 'rgba(235,130,120,0.16)' : 'rgba(255,138,154,0.25)'
  ctx.beginPath()
  ctx.ellipse(-30, 12, 13, 7, 0, 0, Math.PI * 2)
  ctx.ellipse(30, 12, 13, 7, 0, 0, Math.PI * 2)
  ctx.fill()

  // Front hair
  ctx.fillStyle = isDev ? '#151e30' : '#16232b'
  ctx.beginPath()
  ctx.arc(0, -14, 60, Math.PI * 0.98, Math.PI * 2.02)
  ctx.quadraticCurveTo(38, -22, 14, -36)
  ctx.quadraticCurveTo(-8, -18, -32, -32)
  ctx.quadraticCurveTo(-50, -20, -60, -12)
  ctx.closePath()
  ctx.fill()

  const gazeX = state.mood === 'thinking' ? 4.5 : Math.sin(t * 0.6) * 1.5
  const gazeY = state.mood === 'thinking' ? -3.5 : 0
  const eyeY = -6
  const eyeScaleY = Math.max(0.08, 1 - blink * 0.95)

  for (const side of [-1, 1]) {
    const ex = side * 22
    ctx.strokeStyle = isDev ? '#22304a' : '#22363d'
    ctx.lineWidth = 2.6
    ctx.lineCap = 'round'
    ctx.beginPath()
    const browLift = state.mood === 'listening' ? -2.5 : state.mouthOpen * 2
    ctx.moveTo(ex - 11, eyeY - 17 - browLift)
    ctx.quadraticCurveTo(ex, eyeY - 21 - browLift, ex + 11, eyeY - 16 - browLift)
    ctx.stroke()

    ctx.save()
    ctx.translate(ex, eyeY)
    ctx.scale(1, eyeScaleY)

    ctx.fillStyle = '#ffffff'
    ctx.beginPath()
    ctx.ellipse(0, 0, 11, 9.5, 0, 0, Math.PI * 2)
    ctx.fill()

    ctx.fillStyle = isDev ? '#2563eb' : '#0d9488'
    ctx.beginPath()
    ctx.arc(gazeX, gazeY, 6.2, 0, Math.PI * 2)
    ctx.fill()

    ctx.fillStyle = '#0b1120'
    ctx.beginPath()
    ctx.arc(gazeX, gazeY, 3.2, 0, Math.PI * 2)
    ctx.fill()

    ctx.fillStyle = '#ffffff'
    ctx.beginPath()
    ctx.arc(gazeX - 2.2, gazeY - 2.2, 1.8, 0, Math.PI * 2)
    ctx.fill()

    ctx.restore()
  }

  if (isDev) {
    ctx.strokeStyle = 'rgba(191,219,254,0.85)'
    ctx.lineWidth = 2.2
    ctx.strokeRect(-36, eyeY - 11, 28, 21)
    ctx.strokeRect(8, eyeY - 11, 28, 21)
    ctx.beginPath()
    ctx.moveTo(-8, eyeY - 2)
    ctx.lineTo(8, eyeY - 2)
    ctx.stroke()
  }

  // Lip-sync mouth
  const mouthY = 30
  const openPx = state.mouthOpen * 16
  if (openPx < 1.8) {
    ctx.strokeStyle = '#8a4242'
    ctx.lineWidth = 2.6
    ctx.lineCap = 'round'
    ctx.beginPath()
    ctx.moveTo(-12, mouthY)
    ctx.quadraticCurveTo(0, mouthY + (state.mood === 'listening' ? 6.5 : 4.5), 12, mouthY)
    ctx.stroke()
  } else {
    const rx = 11 + Math.sin(t * 14) * 2.5
    const ry = Math.max(3, openPx)
    ctx.fillStyle = '#5c1f28'
    ctx.beginPath()
    ctx.ellipse(0, mouthY + ry * 0.2, rx, ry, 0, 0, Math.PI * 2)
    ctx.fill()
    ctx.fillStyle = 'rgba(255,255,255,0.9)'
    ctx.beginPath()
    ctx.ellipse(0, mouthY - ry * 0.45, rx * 0.72, Math.min(3.5, ry * 0.35), 0, 0, Math.PI)
    ctx.fill()
    ctx.fillStyle = '#c95b6c'
    ctx.beginPath()
    ctx.ellipse(0, mouthY + ry * 0.65, rx * 0.55, ry * 0.35, 0, Math.PI, Math.PI * 2)
    ctx.fill()
  }

  ctx.restore()
}

function useHermesCallClient(baseUrl) {
  const [connected, setConnected] = useState(false)
  const [contacts, setContacts] = useState(DEFAULT_CONTACTS)
  const [activeContact, setActiveContact] = useState(DEFAULT_CONTACTS[0])
  const [language, setLanguage] = useState('ko')
  const [caption, setCaption] = useState('Hands-Free 버튼을 한 번 누르면 조작 없이 바로 대화할 수 있어요.')
  const [mood, setMood] = useState('idle')
  const [handsFree, setHandsFree] = useState(false)
  const [tailscaleLabel, setTailscaleLabel] = useState('LAN')
  const [statusLabel, setStatusLabel] = useState('Connecting…')

  const wsRef = useRef(null)
  const ownerIdRef = useRef(0)
  if (!ownerIdRef.current) {
    ownerIdRef.current = _nextAudioOwnerId++
  }
  const reconnectTimerRef = useRef(null)
  const turnIdRef = useRef(0)
  const langRef = useRef('ko')
  langRef.current = language

  // Full-duplex WebAudio refs
  const audioCtxRef = useRef(null)
  const outAnalyserRef = useRef(null)
  const outDataRef = useRef(new Uint8Array(256))
  const outGainRef = useRef(null)
  const playQueueRef = useRef([])
  const activeSrcRef = useRef(null)
  const isPlayingRef = useRef(false)
  const micStreamRef = useRef(null)
  const micProcRef = useRef(null)
  const micSrcRef = useRef(null)
  const inLevelRef = useRef(0)
  const handsFreeRef = useRef(false)

  const ensureAudioCtx = useCallback(() => {
    if (!audioCtxRef.current) {
      const ctx = new AudioContext()
      const analyser = ctx.createAnalyser()
      analyser.fftSize = 512
      analyser.smoothingTimeConstant = 0.55
      const gain = ctx.createGain()
      gain.gain.value = 0.95
      gain.connect(analyser)
      analyser.connect(ctx.destination)
      audioCtxRef.current = ctx
      outAnalyserRef.current = analyser
      outDataRef.current = new Uint8Array(analyser.frequencyBinCount)
      outGainRef.current = gain
    }
    if (audioCtxRef.current.state === 'suspended') {
      void audioCtxRef.current.resume()
    }
    return audioCtxRef.current
  }, [])

  const getOutputLevel = useCallback(() => {
    if (!isPlayingRef.current || !outAnalyserRef.current) return 0
    outAnalyserRef.current.getByteTimeDomainData(outDataRef.current)
    let sum = 0
    for (let i = 0; i < outDataRef.current.length; i += 1) {
      const v = (outDataRef.current[i] - 128) / 128
      sum += v * v
    }
    return Math.min(1, Math.sqrt(sum / outDataRef.current.length) * 3.2)
  }, [])

  const getInputLevel = useCallback(() => Math.min(1, inLevelRef.current * 6), [])

  const interruptPlayback = useCallback(() => {
    playQueueRef.current = []
    if (activeSrcRef.current) {
      try {
        activeSrcRef.current.onended = null
        activeSrcRef.current.stop()
      } catch {
        // ignore
      }
      activeSrcRef.current = null
    }
    if (isPlayingRef.current) {
      isPlayingRef.current = false
      setMood('idle')
      setStatusLabel(handsFreeRef.current ? 'Live · Hands-Free' : 'Connected')
    }
  }, [])

  const drainQueue = useCallback(() => {
    const next = playQueueRef.current.shift()
    const ctx = audioCtxRef.current
    if (!next || !ctx || !outGainRef.current) {
      isPlayingRef.current = false
      setMood('idle')
      setStatusLabel(handsFreeRef.current ? 'Live · Hands-Free' : 'Connected')
      return
    }
    isPlayingRef.current = true
    setMood('speaking')
    setStatusLabel('Speaking')
    const src = ctx.createBufferSource()
    src.buffer = next
    src.connect(outGainRef.current)
    activeSrcRef.current = src
    src.onended = () => {
      if (activeSrcRef.current === src) {
        activeSrcRef.current = null
        drainQueue()
      }
    }
    src.start()
  }, [])

  const enqueueBase64Wav = useCallback(
    async (b64) => {
      if (!b64 || _activeAudioOwner !== ownerIdRef.current) return
      const ctx = ensureAudioCtx()
      const binary = atob(b64)
      const bytes = new Uint8Array(binary.length)
      for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
      try {
        const audioBuf = await ctx.decodeAudioData(bytes.buffer.slice(0))
        playQueueRef.current.push(audioBuf)
        if (!isPlayingRef.current) drainQueue()
      } catch {
        // ignore
      }
    },
    [drainQueue, ensureAudioCtx]
  )

  const uploadUtterance = useCallback(
    async (wavBlob) => {
      setMood('thinking')
      setStatusLabel('Thinking…')
      const form = new FormData()
      form.append('audio', wavBlob, 'utterance.wav')
      form.append('language', langRef.current)
      form.append('auto_reply', 'true')
      try {
        const res = await fetch(`${baseUrl}/api/stt`, { method: 'POST', body: form })
        const data = await res.json()
        if (!data.text) {
          setMood('idle')
          setStatusLabel(handsFreeRef.current ? 'Live · Hands-Free' : 'Connected')
        }
      } catch {
        setMood('idle')
        setStatusLabel('Offline')
        setCaption('Could not reach Hermes Call server.')
      }
    },
    [baseUrl]
  )

  const stopHandsFree = useCallback(() => {
    handsFreeRef.current = false
    setHandsFree(false)
    if (micProcRef.current) micProcRef.current.disconnect()
    if (micSrcRef.current) micSrcRef.current.disconnect()
    if (micStreamRef.current) micStreamRef.current.getTracks().forEach((t) => t.stop())
    micProcRef.current = null
    micSrcRef.current = null
    micStreamRef.current = null
    interruptPlayback()
    setStatusLabel('Connected')
  }, [interruptPlayback])

  const startHandsFree = useCallback(async () => {
    if (handsFreeRef.current) return
    if (!navigator.mediaDevices?.getUserMedia) {
      setCaption('Microphone API unavailable.')
      return
    }
    try {
      const ctx = ensureAudioCtx()
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 }
      })
      micStreamRef.current = stream
      const src = ctx.createMediaStreamSource(stream)
      micSrcRef.current = src
      const proc = ctx.createScriptProcessor(2048, 1, 1)
      micProcRef.current = proc

      let noiseFloor = 0.008
      let isSpeech = false
      let speechFrames = 0
      let silenceMs = 0
      const preRoll = []
      let utterance = []

      proc.onaudioprocess = (ev) => {
        if (!handsFreeRef.current) return
        const input = ev.inputBuffer.getChannelData(0)
        const copy = new Float32Array(input.length)
        copy.set(input)
        let sum = 0
        for (let i = 0; i < input.length; i += 1) sum += input[i] * input[i]
        const rms = Math.sqrt(sum / input.length)
        inLevelRef.current = rms
        const frameMs = (input.length / ctx.sampleRate) * 1000

        preRoll.push(copy)
        if (preRoll.length > 8) preRoll.shift()

        const baseThresh = Math.max(0.018, noiseFloor * 2.8)
        const thresh = isPlayingRef.current ? Math.max(0.042, baseThresh * 1.9) : baseThresh

        if (rms > thresh) {
          speechFrames += 1
          silenceMs = 0
          if (!isSpeech && speechFrames >= 2) {
            isSpeech = true
            utterance = [...preRoll]
            if (isPlayingRef.current) {
              interruptPlayback()
              wsRef.current?.send(JSON.stringify({ type: 'interrupt' }))
            }
            setMood('listening')
            setStatusLabel('Listening…')
          } else if (isSpeech) {
            utterance.push(copy)
          }
        } else {
          speechFrames = 0
          if (!isSpeech && !isPlayingRef.current) {
            noiseFloor = noiseFloor * 0.96 + rms * 0.04
          }
          if (isSpeech) {
            utterance.push(copy)
            silenceMs += frameMs
            const totalSamples = utterance.reduce((acc, c) => acc + c.length, 0)
            const totalSec = totalSamples / ctx.sampleRate
            if (silenceMs >= 550 || totalSec >= 18) {
              isSpeech = false
              silenceMs = 0
              const merged = new Float32Array(totalSamples)
              let offset = 0
              for (const c of utterance) {
                merged.set(c, offset)
                offset += c.length
              }
              utterance = []
              if (totalSec >= 0.22) {
                const wav = encodeWav16k(downsampleTo16k(merged, ctx.sampleRate))
                void uploadUtterance(wav)
              } else {
                setMood('idle')
                setStatusLabel('Live · Hands-Free')
              }
            }
          }
        }
      }

      const zero = ctx.createGain()
      zero.gain.value = 0
      src.connect(proc)
      proc.connect(zero)
      zero.connect(ctx.destination)

      handsFreeRef.current = true
      setHandsFree(true)
      setStatusLabel('Live · Hands-Free')
      setCaption('편하게 말씀하세요 — 말하면 자동 인식하고 중간에 끼어들 수도 있어요.')
    } catch {
      setCaption('마이크 권한이 필요합니다.')
    }
  }, [ensureAudioCtx, interruptPlayback, uploadUtterance])

  const connect = useCallback(() => {
    if (wsRef.current) {
      try {
        wsRef.current.close()
      } catch {
        // ignore
      }
      wsRef.current = null
    }
    const wsUrl = baseUrl.replace(/^http/i, 'ws').replace(/\/+$/, '') + '/ws/face'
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
      setStatusLabel(handsFreeRef.current ? 'Live · Hands-Free' : 'Connected')
    }

    ws.onmessage = (ev) => {
      let msg
      try {
        msg = JSON.parse(ev.data)
      } catch {
        return
      }
      if (msg.type === 'state' && msg.data) {
        if (Array.isArray(msg.data.contacts) && msg.data.contacts.length) setContacts(msg.data.contacts)
        if (msg.data.active_contact) setActiveContact(msg.data.active_contact)
        if (msg.data.language) setLanguage(msg.data.language)
        if (typeof msg.data.active_turn_id === 'number') turnIdRef.current = msg.data.active_turn_id
        setTailscaleLabel(msg.data.tailscale?.running ? 'Tailscale' : 'LAN')
      } else if (msg.type === 'contact_changed' && msg.data?.contact) {
        interruptPlayback()
        setActiveContact(msg.data.contact)
        setCaption(`${msg.data.contact.name}님과 연결되었습니다.`)
      } else if (msg.type === 'interrupted') {
        if (typeof msg.data?.turn_id === 'number') turnIdRef.current = msg.data.turn_id
        interruptPlayback()
      } else if (msg.type === 'language_changed' && msg.data?.language) {
        setLanguage(msg.data.language)
        setCaption(msg.data.language === 'ko' ? '음성 언어: 한국어 (KO)' : 'Voice language: English (EN)')
      } else if (msg.type === 'transcript' && msg.data?.text) {
        if (typeof msg.data?.turn_id === 'number') turnIdRef.current = msg.data.turn_id
        setCaption(`나: ${msg.data.text}`)
      } else if (msg.type === 'tool_event' && msg.data?.phase === 'pre_tool_call') {
        setCaption(msg.data.ack_text || '확인해 볼게요…')
        if (msg.data.audio_wav_b64) void enqueueBase64Wav(msg.data.audio_wav_b64)
      } else if (msg.type === 'assistant_audio_chunk' && msg.data) {
        if (typeof msg.data.turn_id === 'number' && msg.data.turn_id < turnIdRef.current) return
        if (typeof msg.data.turn_id === 'number') turnIdRef.current = msg.data.turn_id
        setCaption(msg.data.full_text || msg.data.text || '')
        if (msg.data.audio_wav_b64) void enqueueBase64Wav(msg.data.audio_wav_b64)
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
  }, [baseUrl, enqueueBase64Wav, interruptPlayback])

  useEffect(() => {
    _activeAudioOwner = ownerIdRef.current
    connect()
    return () => {
      if (_activeAudioOwner === ownerIdRef.current) _activeAudioOwner = 0
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current)
      stopHandsFree()
      if (wsRef.current) {
        try {
          wsRef.current.close()
        } catch {
          // ignore
        }
      }
    }
  }, [connect, stopHandsFree])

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
        host.notify({ kind: 'warning', message: 'Hermes Call server offline. Run `hermes face start`.' })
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
        host.notify({ kind: 'warning', message: 'Hermes Call server offline. Run `hermes face start`.' })
      }
    },
    [baseUrl]
  )

  const sendText = useCallback(
    async (text) => {
      const trimmed = String(text || '').trim()
      if (!trimmed) return
      interruptPlayback()
      setCaption(`나: ${trimmed}`)
      setMood('thinking')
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
        setCaption('Run `hermes face start` to connect the voice server.')
      }
    },
    [baseUrl, interruptPlayback, language]
  )

  const resetCall = useCallback(async () => {
    haptic('tap')
    stopHandsFree()
    try {
      await fetch(`${baseUrl}/api/call/reset`, { method: 'POST' })
      setCaption('새 통화를 시작합니다.')
    } catch {
      // ignore
    }
  }, [baseUrl, stopHandsFree])

  return {
    connected,
    contacts,
    activeContact,
    language,
    caption,
    mood,
    handsFree,
    tailscaleLabel,
    statusLabel,
    getOutputLevel,
    getInputLevel,
    connect,
    switchContact,
    switchLanguage,
    sendText,
    resetCall,
    toggleHandsFree: () => (handsFreeRef.current ? stopHandsFree() : void startHandsFree())
  }
}

function CallSurface({ compact, baseUrl }) {
  const call = useHermesCallClient(baseUrl)
  const [draft, setDraft] = useState('')
  const [videoLive, setVideoLive] = useState(false)
  const canvasRef = useRef(null)
  const videoRef = useRef(null)
  const pcRef = useRef(null)
  const accent = call.activeContact?.accent_color || '#34d399'
  const animStateRef = useRef({
    contactId: 'aria',
    accent: '#34d399',
    mood: 'idle',
    outLevel: 0,
    inLevel: 0,
    mouthOpen: 0,
    blinkProgress: 0,
    nextBlinkAt: performance.now() + 2600
  })

  animStateRef.current.contactId = call.activeContact?.id || 'aria'
  animStateRef.current.accent = accent
  animStateRef.current.mood = call.mood

  useEffect(() => {
    let cancelled = false
    const tryConnectAvatarVideo = async () => {
      if (pcRef.current || cancelled) return
      try {
        const stResp = await fetch(`${baseUrl}/api/avatar/status`)
        if (!stResp.ok) return
        const st = await stResp.json()
        if (!st.live || cancelled) return

        const pc = new RTCPeerConnection({ iceServers: [{ urls: 'stun:stun.l.google.com:19302' }] })
        pcRef.current = pc
        pc.addTransceiver('video', { direction: 'recvonly' })
        pc.addTransceiver('audio', { direction: 'recvonly' })
        pc.ontrack = (ev) => {
          if (ev.streams[0] && videoRef.current) {
            videoRef.current.srcObject = ev.streams[0]
            setVideoLive(true)
          }
        }
        pc.onconnectionstatechange = () => {
          if (pc.connectionState === 'failed' || pc.connectionState === 'closed' || pc.connectionState === 'disconnected') {
            setVideoLive(false)
            pcRef.current = null
          }
        }
        const offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        await new Promise((resolve) => {
          if (pc.iceGatheringState === 'complete') return resolve()
          const onState = () => {
            if (pc.iceGatheringState === 'complete') {
              pc.removeEventListener('icegatheringstatechange', onState)
              resolve()
            }
          }
          pc.addEventListener('icegatheringstatechange', onState)
          setTimeout(resolve, 1200)
        })
        const resp = await fetch(`${baseUrl}/api/avatar/offer`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sdp: pc.localDescription?.sdp, type: pc.localDescription?.type })
        })
        if (!resp.ok) {
          pc.close()
          pcRef.current = null
          return
        }
        const answer = await resp.json()
        await pc.setRemoteDescription(answer)
      } catch {
        pcRef.current = null
      }
    }
    void tryConnectAvatarVideo()
    const timer = setInterval(() => void tryConnectAvatarVideo(), 8000)
    return () => {
      cancelled = true
      clearInterval(timer)
      if (pcRef.current) {
        try {
          pcRef.current.close()
        } catch {
          // ignore
        }
        pcRef.current = null
      }
    }
  }, [baseUrl])

  useEffect(() => {
    let rafId = 0
    const loop = (now) => {
      const canvas = canvasRef.current
      if (canvas) {
        const ctx = canvas.getContext('2d')
        if (ctx) {
          animStateRef.current.outLevel = call.getOutputLevel()
          animStateRef.current.inLevel = call.getInputLevel()
          drawAvatarFrame(ctx, canvas.width, canvas.height, now, animStateRef.current)
        }
      }
      rafId = requestAnimationFrame(loop)
    }
    rafId = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(rafId)
  }, [call.getInputLevel, call.getOutputLevel])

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
                  call.language === 'ko'
                    ? 'bg-(--ui-surface-elevated) text-(--ui-text-primary)'
                    : 'text-(--ui-text-tertiary)'
                }`,
                children: 'KO'
              }),
              jsx('button', {
                type: 'button',
                onClick: () => void call.switchLanguage('en'),
                className: `rounded-full px-2.5 py-0.5 font-medium ${
                  call.language === 'en'
                    ? 'bg-(--ui-surface-elevated) text-(--ui-text-primary)'
                    : 'text-(--ui-text-tertiary)'
                }`,
                children: 'EN'
              })
            ]
          })
        ]
      }),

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

          jsxs('div', {
            className: 'relative overflow-hidden rounded-full border-2',
            style: {
              width: compact ? '132px' : '192px',
              height: compact ? '132px' : '192px',
              borderColor: call.mood === 'speaking' || call.mood === 'listening' ? accent : 'rgba(255,255,255,0.2)',
              boxShadow:
                call.mood === 'speaking' || call.mood === 'listening'
                  ? `0 0 36px ${accent}55`
                  : '0 14px 36px rgba(0,0,0,0.4)'
            },
            children: [
              jsx('video', {
                ref: videoRef,
                autoPlay: true,
                playsInline: true,
                muted: true,
                style: {
                  position: 'absolute',
                  inset: 0,
                  width: '100%',
                  height: '100%',
                  objectFit: 'cover',
                  display: videoLive ? 'block' : 'none',
                  zIndex: 2
                }
              }),
              jsx('canvas', {
                ref: canvasRef,
                width: 320,
                height: 320,
                style: { width: '100%', height: '100%', display: 'block' }
              })
            ]
          }),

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

          jsx('div', {
            className:
              'w-full max-w-md rounded-2xl border border-(--ui-border-subtle) bg-(--ui-surface-subtle) px-3.5 py-2.5 text-xs leading-relaxed text-(--ui-text-secondary)',
            children: call.connected
              ? call.caption
              : 'Coordinator offline — run `hermes face start` in terminal, then click Reconnect.'
          })
        ]
      }),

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
                onClick: () => call.toggleHandsFree(),
                className: 'rounded-full px-5 py-2 text-xs font-semibold text-black transition-transform',
                style: {
                  backgroundColor: call.handsFree ? '#ffffff' : accent
                },
                children: call.handsFree ? 'Hands-Free ON' : 'Start Hands-Free'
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
  id: 'face',
  name: 'Hermes Face',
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
        host.notify({ kind: 'warning', message: 'Hermes Face server offline. Run `hermes face start`.' })
      }
    }

    ctx.registerMany([
      {
        id: 'page',
        area: ROUTES_AREA,
        data: { path: '/face' },
        render: () => jsx(CallSurface, { compact: false, baseUrl })
      },
      {
        id: 'nav',
        area: SIDEBAR_NAV_AREA,
        order: 65,
        data: { path: '/face', label: 'Face', codicon: 'mic' }
      },
      {
        id: 'palette-open',
        area: PALETTE_AREA,
        data: {
          id: 'face.open',
          label: 'Hermes Face: Open Live Voice',
          keywords: ['face', 'voice', 'avatar', 'live'],
          run: () => host.navigate('/face')
        }
      },
      {
        id: 'palette-aria',
        area: PALETTE_AREA,
        data: {
          id: 'face.contact.aria',
          label: 'Hermes Face: Switch to Aria',
          keywords: ['face', 'aria', 'assistant'],
          run: () => void postQuick('/api/contact', { contact: 'aria' }, 'Switched to Aria')
        }
      },
      {
        id: 'palette-dev',
        area: PALETTE_AREA,
        data: {
          id: 'face.contact.dev',
          label: 'Hermes Face: Switch to Dev',
          keywords: ['face', 'dev', 'coding'],
          run: () => void postQuick('/api/contact', { contact: 'dev' }, 'Switched to Dev')
        }
      },
      {
        id: 'keybind-open',
        area: KEYBINDS_AREA,
        data: {
          id: 'face.open',
          label: 'Open Hermes Face',
          category: 'Hermes Face',
          defaults: ['mod+shift+v'],
          run: () => host.navigate('/face')
        }
      }
    ])
  }
}
