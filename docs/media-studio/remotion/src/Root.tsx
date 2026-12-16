import React from "react";
import { Composition } from "remotion";
import { CapWikiShowcase } from "./CapWikiShowcase";
import { CapWikiTeaser } from "./CapWikiTeaser";
import { DEMOS, FeatureDemo } from "./FeatureDemo";
import { AspectKey, getLayout } from "./primitives";

const ASPECTS: AspectKey[] = ["16x9", "9x16", "4x5", "1x1"];

export const RemotionRoot: React.FC = () => (
  <>
    {ASPECTS.map((a) => {
      const l = getLayout(a);
      return (
        <Composition
          key={`showcase-${a}`}
          id={`showcase-${a}`}
          component={CapWikiShowcase}
          durationInFrames={1620}
          fps={30}
          width={l.W}
          height={l.H}
          defaultProps={{ aspect: a }}
        />
      );
    })}
    {(["16x9", "9x16"] as AspectKey[]).map((a) => {
      const l = getLayout(a);
      return (
        <Composition
          key={`teaser-${a}`}
          id={`teaser-${a}`}
          component={CapWikiTeaser}
          durationInFrames={405}
          fps={30}
          width={l.W}
          height={l.H}
          defaultProps={{ aspect: a }}
        />
      );
    })}
    {DEMOS.flatMap((d) =>
      (["16x9", "9x16"] as AspectKey[]).map((a) => {
        const l = getLayout(a);
        return (
          <Composition
            key={`${d.id}-${a}`}
            id={`${d.id}-${a}`}
            component={FeatureDemo}
            durationInFrames={d.frames}
            fps={30}
            width={l.W}
            height={l.H}
            defaultProps={{ demoId: d.id, aspect: a }}
          />
        );
      })
    )}
  </>
);
