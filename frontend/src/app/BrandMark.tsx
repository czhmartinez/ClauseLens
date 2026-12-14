/** The same first-party mark used in browser chrome and the workspace. */
export function BrandMark({ size = 34 }: { size?: number }) {
  return <img src={`${import.meta.env.BASE_URL}clauselens.svg`} width={size} height={size} className="shrink-0" alt="" />;
}
