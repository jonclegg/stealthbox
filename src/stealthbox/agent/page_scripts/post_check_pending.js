() => {
  const text = (document.body ? document.body.innerText : '').toLowerCase();
  return /human challenge completed|verification successful|loading challenge|verifying you are human|checking your browser/.test(text);
}
