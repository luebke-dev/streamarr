class StudioInput extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buf = new Int16Array(960);
    this.offset = 0;
  }
  process(inputs) {
    const samples = inputs[0]?.[0];
    if (samples)
      for (const value of samples) {
        this.buf[this.offset++] = Math.min(
          32767,
          Math.max(-32768, value * 32768),
        );
        if (this.offset === 960) {
          this.port.postMessage(this.buf.buffer);
          this.offset = 0;
        }
      }
    return true;
  }
}
registerProcessor("studio-input", StudioInput);
