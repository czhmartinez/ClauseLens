/* 行内校验错误文案（blur 触发）：input/textarea/自定义控件共用。 */
interface Props {
  message?: string | null;
  id?: string;
}

export function FieldError({ message, id }: Props) {
  if (!message) return null;
  return (
    <div id={id} role="alert" aria-live="polite"
      className="mt-1 text-xs text-[var(--theme-danger)]">
      {message}
    </div>
  );
}
