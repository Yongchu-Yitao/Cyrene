export function Disclosure({open,id,className,children}){
  const [seen,setSeen]=React.useState(open);
  const [settled,setSettled]=React.useState(open);
  React.useLayoutEffect(()=>{
    if(open)setSeen(true);
    setSettled(open && typeof matchMedia === "function" && matchMedia('(prefers-reduced-motion: reduce)').matches);
  },[open]);
  return <div id={id} className={className ? "motion-disclosure " + className : "motion-disclosure"} data-open={open} data-settled={settled} aria-hidden={!open} inert={open?undefined:''}
    onTransitionEnd={e=>{if(e.target===e.currentTarget && e.propertyName==='grid-template-rows')setSettled(open)}}>
    <div className="motion-clip">{(open||seen)&&children}</div>
  </div>;
}
