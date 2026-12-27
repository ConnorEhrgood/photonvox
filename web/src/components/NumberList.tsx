import { phone, plural } from '../lib/format'

/** So many numbers are read at a glance; more are folded. */
const FEW = 12

export function NumberList({ numbers }: { numbers: string[] }) {
  if (!numbers.length) return null
  const list = <ul className="pv-tr-numbers">{numbers.map((n) => <li key={n}>{phone(n)}</li>)}</ul>
  return numbers.length <= FEW ? list : <details><summary>{plural(numbers.length, 'number')}: {phone(numbers[0])} and {numbers.length - 1} more</summary>{list}</details>
}
