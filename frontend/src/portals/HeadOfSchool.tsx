/* The Head of School's desk.
 *
 * Above every other desk and not a reviewer: the Head of School gets a portal of
 * their own for oversight across the school, which is specified next. Until then
 * this page says so plainly rather than inventing figures nobody has asked for.
 * The server gives this desk nothing but its own session, so there is nothing for
 * it to reach yet either.
 */

export function HeadOfSchoolPortal() {
  return (
    <section className="panel" aria-labelledby="hos-title">
      <div className="panel__head">
        <h2 className="panel__title" id="hos-title">
          Head of School
        </h2>
      </div>
      <p>
        Your portal for overseeing EDU Revolution across your school opens here. It is being
        built next.
      </p>
      <p className="fineprint">You are signed in. Nothing here needs your action yet.</p>
    </section>
  );
}
