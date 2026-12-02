#stage for packaging transfomers
FROM python:3.13-alpine AS packaging-image
RUN mkdir -p /usr/src/base
COPY util/python/transformers-2.5 /usr/src/base
WORKDIR /usr/src/base
RUN pip install -U pip setuptools
RUN python setup.py bdist_wheel
RUN mkdir -p /usr/src/ctrp
COPY transformers/ctrp/python-flask-server /usr/src/ctrp
WORKDIR /usr/src/ctrp
RUN python setup.py bdist_wheel

#stage for installing transformers on server
FROM python:3.13-alpine AS runtime-image
RUN mkdir -p /usr/src/app
RUN mkdir -p /usr/src/app/data
RUN mkdir -p /usr/src/app/info
COPY transformers/ctrp/python-flask-server/info /usr/src/app/info
WORKDIR /usr/src/app/data
COPY util/python/transformers-2.5/config/BiolinkClassMap.txt .
COPY util/python/transformers-2.5/config/prefixMap.json .
ADD https://translator.broadinstitute.org/db/CTRP.sqlite .
WORKDIR /usr/src/app
COPY --from=packaging-image /usr/src/base/dist .
COPY --from=packaging-image /usr/src/ctrp/dist .
RUN pip3 install -I base_transformer-2.5.1-py3-none-any.whl
RUN pip3 install -I ctrp_transformer-2.6.0-py3-none-any.whl
COPY transformers/ctrp/python-flask-server/requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt
EXPOSE 8080
CMD ["nohup","gunicorn", "-w","2","-b","0.0.0.0:8080","openapi_server.__main__:app","--timeout","1800"]
