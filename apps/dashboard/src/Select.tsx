import React, {useEffect, useRef} from 'react';

/** One visual treatment; native selection retains keyboard, mobile and screen-reader behavior. */
export function Select({children, className = '', ...props}: React.SelectHTMLAttributes<HTMLSelectElement>) {
  const ref = useRef<HTMLSelectElement>(null);
  useEffect(() => {
    if (ref.current && !props.title) {
      ref.current.title = ref.current.selectedOptions[0]?.textContent ?? '';
    }
  });
  return <span className="select-control">
    <select {...props} className={className} ref={ref}>{children}</select>
    <span className="select-chevron" aria-hidden="true" />
  </span>;
}
