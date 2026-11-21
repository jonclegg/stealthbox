async ([urls, timeoutMs]) => {
  // Loads each image as the page's own image would load, with its cookies and referrer, so
  // the browser holds its bytes; resolves when all have loaded or failed, or at the timeout.
  const load = (url) => new Promise((resolve) => {
    const image = new Image();
    image.onload = image.onerror = () => resolve();
    image.src = url;
  });
  await Promise.race([Promise.all(urls.map(load)), new Promise((resolve) => setTimeout(resolve, timeoutMs))]);
}
