// The browser resamples the microphone into the 16 kHz AudioContext.
// Send 40 ms at a time, including silent frames for endpoint detection.
class Recorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.offset = 0;
    this.data = new Int16Array(640);
  }
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel) {
      for (const v of channel) {
        this.data[this.offset++] = Math.max(-32768, Math.min(32767, v * 32768));
        if (this.offset === this.data.length) {
          this.port.postMessage(this.data.buffer, [this.data.buffer]);
          this.offset = 0;
          this.data = new Int16Array(640);
        }
      }
    }
    return true;
  }
}
registerProcessor('recorder', Recorder);
