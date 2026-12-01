// E-020 / E-022: a suite whose every task brings its own cases runs exactly those cases. The environment's case
// catalog isn't sampled, and a shared engine's registry has none (its case routes answer 422).
export function perTaskSuite(data: any): boolean {
  const count = Number(data?.tasks?.count ?? 0);
  const own = Object.keys(data?.tasks?.own_cases ?? {}).length;
  return count > 0 && own === count;
}
