/* Depth Cinema - builds one eye's view from a picture and its depth.
   Every picture row is treated as a chain of short segments that slide sideways by
   their depth. Nearer segments win where they overlap. Background beside near objects is
   stretched; a segment stretched past `tear`, and the picture's left and right borders,
   are filled with mirrored background instead. */
#include <stdint.h>
#include <stdlib.h>
#include <math.h>
#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif

static inline uint8_t clamp8(float v){ return v<=0.f?0:(v>=255.f?255:(uint8_t)(v+0.5f)); }

static inline void sample(const uint8_t*row,int w,float sx,uint8_t*o){
  if(sx<0.f)sx=0.f; if(sx>(float)(w-1))sx=(float)(w-1);
  int i=(int)sx; float f=sx-(float)i;
  if(f<0.004f){ const uint8_t*p=row+3*i; o[0]=p[0];o[1]=p[1];o[2]=p[2]; return; }
  int a=i>0?i-1:0, b=i, c=i+1<w?i+1:w-1, d=i+2<w?i+2:w-1;
  float f2=f*f,f3=f2*f;                         /* Catmull-Rom keeps fine detail */
  float w0=-0.5f*f3+f2-0.5f*f, w1=1.5f*f3-2.5f*f2+1.f, w2=-1.5f*f3+2.f*f2+0.5f*f, w3=0.5f*f3-0.5f*f2;
  for(int k=0;k<3;k++) o[k]=clamp8(w0*row[3*a+k]+w1*row[3*b+k]+w2*row[3*c+k]+w3*row[3*d+k]);
}

/* src: w*h BGR. disp: w*h floats, sideways shift in pixels, larger = nearer.
   sign: +1 left eye, -1 right eye. Rows y0..y1 only, so rows can be shared by threads. */
API int dc_warp(const uint8_t*src,const float*disp,int w,int y0,int y1,float sign,float tear,
                uint8_t*out,int64_t out_stride){
  float*z=(float*)malloc(sizeof(float)*w), *m=(float*)malloc(sizeof(float)*w);
  if(!z||!m){free(z);free(m);return 1;}
  for(int y=y0;y<y1;y++){
    const uint8_t*row=src+(int64_t)3*w*y; const float*d=disp+(int64_t)w*y;
    uint8_t*o=out+out_stride*y;
    for(int x=0;x<w;x++){z[x]=-1e9f;m[x]=-1.f;}
    for(int x=0;x<w-1;x++){
      float t0=(float)x+sign*d[x], t1=(float)(x+1)+sign*d[x+1], span=t1-t0;
      if(span<=0.f||span>tear) continue;
      int i0=(int)ceilf(t0), i1=(int)floorf(t1);
      if(i0<0)i0=0; if(i1>w-1)i1=w-1;
      for(int i=i0;i<=i1;i++){
        float a=((float)i-t0)/span, zz=d[x]+a*(d[x+1]-d[x]);
        if(zz>z[i]){z[i]=zz;m[i]=(float)x+a;}
      }
    }
    for(int x=0;x<w;){
      if(m[x]>=0.f){x++;continue;}
      int a=x; while(x<w&&m[x]<0.f)x++;
      int b=x;                                   /* gap is [a,b) */
      int left=a>0, right=b<w;
      if(!left&&!right){ for(int i=a;i<b;i++)m[i]=(float)i; break; }
      int use_left = left && (!right || z[a-1]<=z[b]);
      if(use_left){ float s=m[a-1]; for(int i=a;i<b;i++){ float v=s-(float)(i-a+1); m[i]=v<0.f?-v:v; } }
      else { float s=m[b]; for(int i=b-1;i>=a;i--){ float v=s+(float)(b-i); m[i]=v>(float)(w-1)?2.f*(w-1)-v:v; } }
    }
    for(int x=0;x<w;x++) sample(row,w,m[x],o+3*x);
  }
  free(z);free(m);return 0;
}
