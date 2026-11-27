export default function Dropdown({ title, children, open = false, flush = true }) {
  return (
    <details className="dropdown" open={open}>
      <summary>{title}</summary>
      <div className={`dropdown-body${flush ? ' flush' : ''}`}>{children}</div>
    </details>
  );
}
