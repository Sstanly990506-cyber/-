import { enhanceOrderImage } from './orders-ai-image.js?v=20261203-code-improvements-3';

self.onmessage = async ({ data: file }) => {
  let bitmap;
  try {
    bitmap = await createImageBitmap(file);
    const image = await enhanceOrderImage(bitmap, () => new OffscreenCanvas(1, 1), async (canvas, quality) => {
      const blob = await canvas.convertToBlob({ type: 'image/jpeg', quality });
      return new FileReaderSync().readAsDataURL(blob);
    });
    self.postMessage({ image });
  } catch (error) {
    self.postMessage({ error: error.message });
  } finally {
    bitmap?.close();
  }
};
