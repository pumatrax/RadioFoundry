// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2026 pumatrax
'use strict';
(() => {
	const button = document.createElement('button');
	const status = document.createElement('p');
	button.textContent = 'Enable computer microphone';
	button.setAttribute('aria-pressed', 'false');
	status.className = 'm';
	status.textContent = 'PTT uses the radio microphone. Close other USRP audio programs before enabling computer microphone.';
	$('ptt').after(button, status);
	let mic, stream, context, processor, cancelConnect, held = false, enabling = false, selected = false, generation = 0;
	let samples = new DataView(new ArrayBuffer(320)), used = 0, phase = 0;
	const radioPress = press, radioRelease = release;

	function message(text) { status.textContent = text; }
	function endHold() {
		if (!held) return;
		held = false;
		used = 0;
		if (mic && mic.readyState === WebSocket.OPEN) mic.send('up');
		if (down.delete(ptt) && els[ptt]) els[ptt].forEach(e => e.classList.remove('dn'));
	}
	function stop(text, failed = false) {
		generation++;
		enabling = false;
		if (cancelConnect) { cancelConnect(); cancelConnect = null; }
		endHold();
		if (processor) processor.disconnect();
		if (stream) stream.getTracks().forEach(t => t.stop());
		if (context) context.close();
		if (mic) { mic.onclose = null; mic.close(); }
		mic = stream = context = processor = null;
		selected = failed;
		button.textContent = failed ? 'Use radio microphone' : 'Enable computer microphone';
		button.setAttribute('aria-pressed', failed ? 'true' : 'false');
		message(text || 'PTT uses the radio microphone.');
	}
	press = b => {
		if (b !== ptt || !selected) return radioPress(b);
		if (!ctl || !ws || ws.readyState !== WebSocket.OPEN || !mic || mic.readyState !== WebSocket.OPEN) {
			message('Computer microphone unavailable; turn it off or reconnect.');
			return;
		}
		if (held) return;
		held = true;
		used = phase = 0;
		down.add(b);
		els[b].forEach(e => e.classList.add('dn'));
		mic.send('down');
		message('Sending computer microphone while PTT is held.');
	};
	release = b => {
		if (b !== ptt || !selected) return radioRelease(b);
		endHold();
		if (mic && mic.readyState === WebSocket.OPEN) message('Computer microphone ready.');
	};
	button.onclick = async () => {
		if (selected || enabling) {
			stop();
			return;
		}
		radioRelease(ptt);
		selected = enabling = true;
		const attempt = ++generation;
		button.textContent = 'Cancel microphone';
		try {
			if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia)
				throw new Error('Browser microphone access is unavailable');
			if (!ctl || !hi || !hi.audio) throw new Error('Radio control or network audio is unavailable');
			context = new AudioContext();
			if (context.sampleRate < 8000) throw new Error('Unsupported microphone sample rate');
			await context.resume();
			if (attempt !== generation) return;
			const acquired = await navigator.mediaDevices.getUserMedia({audio: true});
			if (attempt !== generation) { acquired.getTracks().forEach(t => t.stop()); return; }
			stream = acquired;
			mic = new WebSocket('ws://' + location.host + '/mic');
			await new Promise((resolve, reject) => {
				mic.onopen = resolve;
				mic.onerror = () => reject(new Error('Cannot connect microphone helper'));
				mic.onclose = () => reject(new Error('Microphone helper disconnected'));
				cancelConnect = () => reject(new Error('Microphone connection canceled'));
			});
			cancelConnect = null;
			if (attempt !== generation) return;
			const source = context.createMediaStreamSource(stream), filter = context.createBiquadFilter();
			filter.type = 'lowpass';
			filter.frequency.value = 3400;
			processor = context.createScriptProcessor(1024, 1, 1);
			const silence = context.createGain();
			silence.gain.value = 0;
			source.connect(filter);
			filter.connect(processor);
			processor.connect(silence);
			silence.connect(context.destination);
			processor.onaudioprocess = ev => {
				if (!held || !mic || mic.readyState !== WebSocket.OPEN) return;
				for (const value of ev.inputBuffer.getChannelData(0)) {
					phase += 8000;
					if (phase < context.sampleRate) continue;
					phase -= context.sampleRate;
					samples.setInt16(used++ * 2, Math.round(Math.max(-1, Math.min(1, value)) * 32767), true);
					if (used === 160) {
						if (mic.bufferedAmount > 640) {
							stop('Microphone connection is congested. PTT released.', true);
							return;
						}
						mic.send(samples.buffer);
						samples = new DataView(new ArrayBuffer(320));
						used = 0;
					}
				}
			};
			mic.onmessage = ev => {
				if (attempt === generation) stop('Microphone stopped: ' + ev.data, true);
			};
			mic.onclose = () => {
				if (attempt === generation) stop('Microphone disconnected. PTT released.', true);
			};
			stream.getTracks().forEach(t => t.onended = () => {
				if (attempt === generation) stop('Microphone disconnected. PTT released.', true);
			});
			selected = true;
			enabling = false;
			button.textContent = 'Use radio microphone';
			button.setAttribute('aria-pressed', 'true');
			message('Computer microphone ready. Hold PTT to transmit.');
		} catch (err) {
			if (attempt === generation) stop('Microphone unavailable: ' + err.message, true);
		}
	};
	document.addEventListener('visibilitychange', () => {
		if (document.hidden && (selected || enabling)) stop('Microphone stopped when the page was hidden.', true);
	});
	addEventListener('pagehide', () => { if (selected || enabling) stop(); });
})();
