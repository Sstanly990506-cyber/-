export async function enhanceOrderImage(image, createCanvas, encode) {
  let maxDimension = 1600;
  let quality = 0.82;
  for (let attempt = 0; attempt < 6; attempt += 1) {
    const scale = Math.min(1, maxDimension / Math.max(image.width, image.height));
    const canvas = createCanvas();
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    const context = canvas.getContext('2d', { willReadFrequently: true });
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height);
    for (let index = 0; index < pixels.data.length; index += 4) {
      const gray = (pixels.data[index] * 0.299) + (pixels.data[index + 1] * 0.587) + (pixels.data[index + 2] * 0.114);
      const contrast = Math.max(0, Math.min(255, ((gray - 128) * 1.35) + 128));
      pixels.data[index] = contrast;
      pixels.data[index + 1] = contrast;
      pixels.data[index + 2] = contrast;
    }
    context.putImageData(pixels, 0, 0);
    const encoded = await encode(canvas, quality);
    if (encoded.length <= 1_800_000) return encoded;
    maxDimension = Math.round(maxDimension * 0.82);
    quality = Math.max(0.6, quality - 0.06);
  }
  throw new Error('圖片壓縮後仍過大，請裁切圖片或改拍較清晰的工單。');
}
