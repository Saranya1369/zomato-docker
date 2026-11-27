export default function Progress({ value }) {
  const width = Math.max(0, Math.min(100, Number(value) || 0));
  return <div className="bar"><div style={{ width: `${width}%` }} /></div>;
}
