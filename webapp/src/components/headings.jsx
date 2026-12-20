// Headings follow the page's structure: one h1 per page (its name: the page's, the commit's...), its sections h2,
// theirs h3..., without skipping levels, so that screen readers can list and jump between them. How big a heading
// looks is apart: the classes .qa-h1 to .qa-h6 (App.css) give the size of an h1-h6 whatever the level.
// Components shown at different depths (a card on its own page, or under a person's name) take their level from
// <HeadingLevel>: the level of a heading where they are, 2 under the page's title.
import { createContext, useContext } from "react";
import { Callout as BlueprintCallout, Classes, Utils } from "@blueprintjs/core";


const HeadingLevelContext = createContext(2);
export const useHeadingLevel = () => useContext(HeadingLevelContext);

// `level`: of the headings inside, else one below the headings where it is (the content of a section)
export const HeadingLevel = ({ level, children }) => {
  const current = useHeadingLevel();
  return <HeadingLevelContext value={level ?? current + 1}>{children}</HeadingLevelContext>;
};

// A Blueprint heading (Classes.HEADING) at `level` (else the level where it is) that looks like an h`look`
export const Heading = ({ level, look, className, ...props }) => {
  const current = useHeadingLevel();
  const Tag = `h${Math.min(level ?? current, 6)}`;
  const classes = [Classes.HEADING, look && `h${look}` !== Tag && `qa-h${look}`, className].filter(Boolean).join(' ');
  return <Tag className={classes} {...props}/>;
};

// Blueprint's Callout, its title a heading at the level where it is (Blueprint's is always an h5), the same size
export const Callout = ({ title, children, ...props }) => {
  if (!title) return <BlueprintCallout {...props}>{children}</BlueprintCallout>;
  const title_only = Utils.isReactNodeEmpty(children);
  return <BlueprintCallout {...props}>
    <Heading look={5} style={title_only ? { marginBottom: 0 } : undefined}>{title}</Heading>
    {children}
  </BlueprintCallout>;
};

// Blueprint's Section, its title at the level where it is (Blueprint's is an h6): <Section titleRenderer={SectionTitle}>
export const SectionTitle = props => <Heading look={6} {...props}/>;
