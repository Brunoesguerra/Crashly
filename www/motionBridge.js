const fallbackMotion = {
  addListener(eventName, callback) {
    if (eventName !== "accel") {
      return Promise.resolve({
        remove: async () => {}
      });
    }

    const handler = (event) => {
      const source = event.accelerationIncludingGravity || event.acceleration || {};
      callback({
        x: source.x ?? 0,
        y: source.y ?? 0,
        z: source.z ?? 0
      });
    };

    window.addEventListener("devicemotion", handler, { passive: true });
    return Promise.resolve({
      remove: async () => {
        window.removeEventListener("devicemotion", handler);
      }
    });
  }
};

export const Motion = window.Capacitor?.Plugins?.Motion || fallbackMotion;
