// The one Node function the tests use to read a stylesheet as written (Header.test.tsx);
// the app runs in a browser, so the project carries no Node types.
declare module 'node:fs' {
  export function readFileSync(path: URL, encoding: 'utf8'): string;
}
