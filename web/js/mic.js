// Send mono PCM to the dashboard in short chunks. No microphone monitoring.
class SpideyCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Int16Array(1600);
    this.offset = 0;
  }
  process(inputs) {
    const input = inputs[0][0];
    if (!input) return true;
    for (const sample of input) {
      this.samples[this.offset++] = Math.round(Math.max(-1, Math.min(1, sample)) * 32767);
      if (this.offset === this.samples.length) {
        this.port.postMessage(this.samples);
        this.offset = 0;
      }
    }
    return true;
  }
}
registerProcessor('spidey-capture', SpideyCapture);
