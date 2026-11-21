(frame) => {
  // Where the frame's own viewport starts: inside its border and padding.
  const box = frame.getBoundingClientRect();
  const style = getComputedStyle(frame);
  return [box.left + frame.clientLeft + parseFloat(style.paddingLeft), box.top + frame.clientTop + parseFloat(style.paddingTop)];
}
