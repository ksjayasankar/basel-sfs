/** localStorage that never throws (private mode, quota, disabled storage): as v1's `store`. */
export const store = {
  get(key: string): string | null {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  },
  set(key: string, value: string): void {
    this.trySet(key, value);
  },
  /** Saves and tells whether it worked (false: storage full or disabled). */
  trySet(key: string, value: string): boolean {
    try {
      localStorage.setItem(key, value);
      return true;
    } catch {
      return false;
    }
  },
};
