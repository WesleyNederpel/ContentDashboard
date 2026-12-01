/** Runs async jobs one after the other (a job starts only when the one before it has finished, failed or not). A failure goes to `onError`, never out of `run`. */
export function createSerialQueue(onError: (err: unknown) => void): { run(job: () => Promise<void>): Promise<void> } {
  let tail: Promise<void> = Promise.resolve();
  return {
    run(job) {
      tail = tail.then(job).catch(onError);
      return tail;
    },
  };
}
